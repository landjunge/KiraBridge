"""Local offline store: <data>/appcards/<platform>/<card id>/<version>.kbcard.

New versions are taken over from <data>/appcards/incoming and from configured source folders.

Only direct import exists, so no stored package is trusted: trust needs a signed catalog.
"""

import hashlib
import json
import os
import threading
import uuid
from pathlib import Path

from kirabridge.private_files import write_private

from . import package, schema


def _order(path: Path) -> int:
    return int(path.stem) if path.stem.isdigit() else 0


def _proofs(item: dict) -> dict[str, str]:
    """Each run in the package, with the time it was last carried over."""
    result = {}
    for receipt in item["receipts"]:
        run = {k: v for k, v in receipt.items() if k != "carried"}
        result[schema.digest(run)] = str((receipt.get("carried") or {}).get("utc", ""))
    return result


def _content(card: dict) -> dict:
    """What a card says, whatever order it lists its actions in."""
    return {**card, "actions": {a["id"]: a for a in card["actions"]}}


def _covers(new: dict, old: dict) -> bool:
    """Same card, and every run of `old` is in `new`, carried no less recently."""
    have = _proofs(new)
    return _content(new["card"]) == _content(old["card"]) and all(
        run in have and have[run] >= carried for run, carried in _proofs(old).items()
    )


_store_lock = threading.RLock()


def add(root: Path, data: bytes) -> dict:
    # Search and Control Center can discover the same version on different threads.
    with _store_lock:
        return _add(root, data)


def _add(root: Path, data: bytes) -> dict:
    """Validate in memory, then keep the exact bytes. A version never changes its card; only
    a package that keeps every run and adds evidence replaces the stored one.
    """
    item = package.load(data)
    card = item["card"]
    folder = root / card["platform"] / schema.ident(card["id"], "id")
    target = folder / f"{card['version']}.kbcard"
    if target.exists():
        if target.read_bytes() == data:
            return {**item, "imported": False}
        stored = package.read(target)
        if _covers(stored, item):
            return {**item, "imported": False}
        if not _covers(item, stored):
            raise schema.CardError("this version already exists with different content")
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = folder / f".{card['version']}.{uuid.uuid4().hex}.tmp"
    try:
        write_private(temporary, data)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)
    return {**item, "imported": True}


def sources(root: Path) -> list[Path]:
    """Folders the user chose to take cards from."""
    try:
        value = json.loads((root / "sources.json").read_bytes())
    except (OSError, ValueError):
        return []
    return [Path(v) for v in value if isinstance(v, str)] if isinstance(value, list) else []


def add_source(root: Path, directory: Path) -> list[str]:
    with _store_lock:
        return _add_source(root, directory)


def _add_source(root: Path, directory: Path) -> list[str]:
    directory = directory.expanduser().resolve()
    if not directory.is_dir():
        raise schema.CardError("source folder does not exist")
    listed = [str(p) for p in sources(root)]
    if str(directory) not in listed:
        listed.append(str(directory))
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = root / f".sources.{uuid.uuid4().hex}.tmp"
        try:
            write_private(temporary, json.dumps(listed).encode())
            os.replace(temporary, root / "sources.json")
        finally:
            temporary.unlink(missing_ok=True)
    return listed


def _sums(folder: Path) -> dict[str, str]:
    try:
        lines = (folder / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return {}
    return {name.strip(): digest for digest, _, name in (x.partition("  ") for x in lines)}


def sync(root: Path) -> list[str]:
    """Take over every new card version from the sources; report what could not be taken."""
    problems = []
    configured = sources(root)
    for folder in (root / "incoming", *configured):
        if not folder.is_dir():
            if folder in configured:
                problems.append(f"{folder}: source folder is missing")
            continue
        sums = _sums(folder)
        for path in sorted([*folder.glob("*.kbcard"), *folder.glob("*/*.kbcard")]):
            try:
                if path.stat().st_size > package.MAX_TOTAL:
                    raise schema.CardError("package too large")
                data = path.read_bytes()
                listed = sums.get(path.name) if path.parent == folder else None
                if listed and listed != hashlib.sha256(data).hexdigest():
                    raise schema.CardError("does not match SHA256SUMS")
                add(root, data)
            except (OSError, ValueError) as exc:
                problems.append(f"{path.name}: {exc}")
    return problems


def card(root: Path, platform: str, card_id: str) -> dict | None:
    """The newest version of one card, or None when it is absent or damaged."""
    try:
        folder = root / platform / schema.ident(card_id, "id")
        versions = sorted(folder.glob("*.kbcard"), key=_order)
        item = package.read(versions[-1]) if versions else None
    except (OSError, ValueError):
        return None
    return item if item and item["card"]["id"] == card_id else None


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
