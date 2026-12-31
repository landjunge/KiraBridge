"""Local offline store: <data>/appcards/<platform>/<card id>/<version>.kbcard.

New versions are taken over from <data>/appcards/incoming and from configured source folders.

Only direct import exists, so no stored package is trusted: trust needs a signed catalog.
"""

import copy
import hashlib
import json
import os
import re
import stat
import threading
import uuid
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from kirabridge.private_files import write_private

from . import package, schema

_BUNDLED = Path(__file__).parent / "bundled" / "macos"


class Bundled(NamedTuple):
    """A read-only wheel entry. Nothing here is copied into the user's card library."""

    path: Path
    version: int
    digest: str
    platform: str = "macos"
    packed: tuple | None = None

    def check(self, item):
        card = item["card"]
        if (
            self.digest != item["sha256"]
            or card["platform"] != self.platform
            or self.path.name != f"{card['id']}-{card['version']}.kbcard"
        ):
            raise schema.CardError("bundled package does not match manifest")
        return item

    def read(self):
        if self.packed:
            return copy.deepcopy(self.packed[0])
        regular_stamp(self.path)
        return self.check(package.read(self.path))


def regular_stamp(path):
    """Wheel resources must be ordinary files, never links outside the distribution."""
    data = path.lstat()
    if not stat.S_ISREG(data.st_mode):
        raise schema.CardError("expected a regular wheel resource")
    return data.st_dev, data.st_ino, data.st_ctime_ns, data.st_mtime_ns, data.st_size


@lru_cache(maxsize=4)
def _manifest(path, stamp, platform="macos"):
    if stamp[-1] > package.MAX_TOTAL:
        raise schema.CardError("bundled manifest too large")
    return parse_manifest(path.parent, path.read_text(encoding="utf-8").splitlines(), platform)


def parse_manifest(directory, lines, platform):
    result = {}
    seen = set()
    for line in lines:
        digest, _, name = line.partition("  ")
        match = re.fullmatch(r"(.+)-([1-9][0-9]*)\.kbcard", name)
        if not match or not re.fullmatch("[a-f0-9]{64}", digest) or name in seen:
            raise schema.CardError("invalid bundled SHA256SUMS entry")
        seen.add(name)
        cid = schema.ident(match[1], "bundled card id")
        entry = Bundled(directory / name, int(match[2]), digest, platform)
        if cid not in result or entry.version > result[cid].version:
            result[cid] = entry
    return result


def bundled(platform, problems=None):
    from . import runtime

    if platform != "macos" or runtime.host_platform() != platform or not _BUNDLED.is_dir():
        return {}
    try:
        if _BUNDLED.is_symlink() or _BUNDLED.parent.is_symlink():
            raise schema.CardError("invalid bundled card directory")
        path = _BUNDLED / "SHA256SUMS"
        return _manifest(path, regular_stamp(path))
    except (OSError, ValueError) as exc:
        if problems is not None:
            problems.append(f"bundled macOS cards: {exc}")
        return {}


def github_root(root, platform):
    return root / ".atlas" / platform


def imported(root, platform, revision=None):
    base = github_root(root, platform)
    pointer = base / "current"
    if revision:
        revision.observe(pointer, os.lstat)
    try:
        stamp = regular_stamp(pointer)
    except FileNotFoundError:
        return {}
    from .github import generation

    if stamp[-1] != 105 or base.is_symlink() or base.parent.is_symlink():
        raise schema.CardError("invalid Atlas pointer")
    token = pointer.read_text(encoding="ascii")
    if not re.fullmatch("[a-f0-9]{40}-[a-f0-9]{64}", token):
        raise schema.CardError("invalid Atlas revision")
    path = base / token
    if revision:
        revision.observe(path, os.lstat)
    return generation(path, regular_stamp(path), platform)[0]


def published(root, platform, problems=None, revision=None, candidate=None):
    if (
        revision
        and platform == "macos"
        and revision.observe(_BUNDLED / "SHA256SUMS", os.lstat) is None
    ):
        entries = {}
    else:
        entries = dict(bundled(platform, problems))
    try:
        atlas = imported(root, platform, revision) if candidate is None else candidate
        for cid, entry in atlas.items():
            wheel = entries.get(cid)
            if wheel and entry.version < wheel.version:
                continue
            if wheel and entry.version == wheel.version and entry.digest != wheel.digest:
                if not _covers(entry.read(), wheel.read()):
                    continue
            entries[cid] = entry
    except (OSError, ValueError) as exc:
        if revision:
            revision.complete = False
        if problems is not None:
            problems.append(f"Atlas: {exc}")
    return entries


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


def bundle_conflicts(root, platform):
    """Report version collisions in the console, without replacing either package."""
    problems = []
    for cid, entry in published(root, platform, problems).items():
        target = root / platform / cid / f"{entry.version}.kbcard"
        if not target.is_file():
            continue
        try:
            local = package.read(target)
            if local["sha256"] == entry.digest or _covers(local, entry.read()):
                continue
            problems.append(f"{entry.path.name}: different bundled content, kept local package")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            problems.append(f"{entry.path.name}: {exc}")
    return problems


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


def sources(root: Path, *, strict=False) -> list[Path]:
    """Folders the user chose to take cards from."""
    try:
        value = json.loads((root / "sources.json").read_bytes())
    except (FileNotFoundError, ValueError):
        return []
    except OSError:
        if strict:
            raise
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
    except (FileNotFoundError, UnicodeDecodeError):
        return {}
    return {name.strip(): digest for digest, _, name in (x.partition("  ") for x in lines)}


def sync(root: Path) -> list[str]:
    """Take over every new card version from the sources; report what could not be taken."""
    return sync_sources(root, sources(root))[0]


def sync_sources(root: Path, configured: list[Path]) -> tuple[list[str], bool]:
    """Keep stable validation errors, but retry I/O failures even with unchanged metadata."""
    problems = []
    complete = True
    for folder in (root / "incoming", *configured):
        if not folder.is_dir():
            if folder in configured:
                problems.append(f"{folder}: source folder is missing")
            continue
        try:
            sums = _sums(folder)
        except OSError as exc:
            problems.append(f"{folder}/SHA256SUMS: {exc}")
            complete = False
            continue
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
                if isinstance(exc, OSError):
                    complete = False
                problems.append(f"{path.name}: {exc}")
    return problems, complete


def _card(folder, platform, public, *, reader=package.read):
    local = max(folder.glob("*.kbcard"), key=_order, default=None)
    if public and (local is None or public.version > _order(local)):
        try:
            if public.packed:
                return public.read()
            regular_stamp(public.path)
            return public.check(reader(public.path))
        except (OSError, ValueError):
            if local is None:
                raise
    if local is not None:
        item = reader(local)
        if item["card"]["id"] != folder.name or item["card"]["platform"] != platform:
            raise schema.CardError("package does not match its store location")
        return item
    return None


def card(root: Path, platform: str, card_id: str) -> dict | None:
    """The newest version. The local package wins a tie, including all its evidence."""
    try:
        folder = root / platform / schema.ident(card_id, "id")
        return _card(
            folder, platform, published(root, platform).get(card_id), reader=package.read_active
        )
    except (OSError, ValueError):
        return None


def cards(root: Path, platform: str):
    """Newest version per card; a damaged entry is reported, never silently skipped."""
    base = root / platform
    public = published(root, platform)
    names = {path.name for path in base.iterdir()} if base.is_dir() else set()
    for name in sorted(names | public.keys()):
        try:
            item = _card(base / name, platform, public.get(name))
            if item is not None:
                yield item
        except (OSError, ValueError) as exc:
            yield {"error": f"{name}: {exc}"}
