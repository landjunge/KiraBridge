"""A file named without its path: the one file of that name inside the caller's folders.

Only for reading. Spotlight does not index everything, so "only one found" is not proof that
there is only one, and a change therefore still needs the full path.
"""

import os
import plistlib
import stat
import subprocess
import sys
import unicodedata
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope

SHOWN = 8


def snapshot(value: str, scope: PathScope) -> dict:
    """One scoped filesystem observation. Never follow a symlink or ask the app."""
    root, relative = scope.split(value)
    if not relative.parts:
        with scope.directory(str(root)) as fd:
            found = os.fstat(fd)
    else:
        with scope.parent(value) as (fd, name):
            try:
                found = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return {"exists": False}
    if not (stat.S_ISDIR(found.st_mode) or stat.S_ISREG(found.st_mode)):
        raise BridgeError("path_denied", "Expected a regular file or directory")
    folder = stat.S_ISDIR(found.st_mode)
    info = {
        "exists": True,
        "kind": "directory" if folder else "file",
        "name": Path(value).name,
        "modified_unix_s": found.st_mtime,
        "source": "filesystem_stat",
    }
    if not folder:
        info["bytes"] = found.st_size
        if hasattr(found, "st_blocks"):
            info["allocated_bytes"] = found.st_blocks * 512
    if hasattr(found, "st_birthtime"):
        info["created_unix_s"] = found.st_birthtime
    if hasattr(found, "st_flags") and hasattr(stat, "UF_IMMUTABLE"):
        info["user_immutable"] = bool(found.st_flags & stat.UF_IMMUTABLE)
    return info


def spotlight(name: str, root: str) -> list[str]:
    if sys.platform != "darwin":
        return []
    done = subprocess.run(
        ["/usr/bin/mdfind", "-0", "-onlyin", root, f'kMDItemFSName == "{name}"c'],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    return [p for p in done.stdout.split("\0") if p]


def same_name(path: str, name: str) -> bool:
    def fold(text):
        return unicodedata.normalize("NFC", text).casefold()

    return fold(Path(path).name) == fold(name)


def by_name(action: dict, values: dict, scope: PathScope, allowed) -> dict:
    """``values`` with every bare file name replaced by its path. ``allowed(path)`` says
    whether the caller may use a path."""
    named = [
        n
        for n, spec in action["params"].items()
        if spec["type"] == "app_object"
        and isinstance(values.get(n), str)
        and values[n]
        and "/" not in values[n]
        and not values[n].startswith("kbref:")
    ]
    if not named:
        return values
    if action.get("effect") != "read":
        raise BridgeError("target_path_required", "Changing a file needs its absolute path")
    result = dict(values)
    for n in named:
        name = values[n]
        if any(c in name for c in '"\\*') or name in (".", ".."):
            raise BridgeError("target_path_required", "This name needs its absolute path")
        found = sorted(
            {
                p
                for root in scope.roots
                for p in spotlight(name, str(root))
                if same_name(p, name) and allowed(p)
            }
        )
        if not found:
            raise BridgeError("target_missing", "No file of this name was found; give its path")
        if len(found) > 1:
            more = f" (+{len(found) - SHOWN})" if len(found) > SHOWN else ""
            raise BridgeError("ambiguous_target", f"mehrdeutig: {', '.join(found[:SHOWN])}{more}")
        result[n] = found[0]
    return result


def _comment(path):
    result = subprocess.run(
        ["/usr/bin/xattr", "-pxs", "com.apple.metadata:kMDItemFinderComment", str(path)],
        capture_output=True,
        timeout=1,
        check=True,
    )
    return plistlib.loads(bytes.fromhex(result.stdout.decode("ascii")), fmt=plistlib.FMT_BINARY)


def _observe_comment(action_id, values, allowed):
    try:
        path = Path(values["object"])
        expected = unicodedata.normalize("NFC", values["value"])
        if not expected or not path.is_absolute() or not allowed(str(path)) or path.is_symlink():
            return None
        if not (path.is_file() if action_id == "set.file.comment" else path.is_dir()):
            return None
        before = path.lstat()
    except (OSError, ValueError, KeyError, TypeError, BridgeError):
        return None

    def verified():
        def same_target():
            current = path.lstat()
            return (current.st_dev, current.st_ino) == (before.st_dev, before.st_ino) and allowed(
                str(path)
            )

        try:
            if not same_target():
                return False
            actual = _comment(path)
            return (
                isinstance(actual, str)
                and unicodedata.normalize("NFC", actual) == expected
                and same_target()
            )
        except (
            OSError,
            ValueError,
            TypeError,
            subprocess.SubprocessError,
            plistlib.InvalidFileException,
            BridgeError,
        ):
            return False

    return verified


def observe_change(action_id, values, allowed):
    """Prepare a separate filesystem check for a change in a single directory."""
    if action_id in {"set.file.comment", "set.folder.comment"}:
        return _observe_comment(action_id, values, allowed)
    if action_id not in {
        "script.make.folder",
        "script.make.file",
        "script.move.disk-item",
        "script.move.folder",
        "script.move.file",
        "set.alias.name",
        "set.disk-item.name",
        "set.file-package.name",
        "set.property-list-file.name",
        "set.xml-file.name",
        "set.file.name",
        "set.folder.name",
        "set.file.name-extension",
        "script.move",
    }:
        return None

    def identity(path):
        value = path.lstat()
        return value.st_dev, value.st_ino

    try:
        create = action_id in {"script.make.folder", "script.make.file"}
        move = action_id.startswith("script.move")
        source = None if create else Path(values["object"])
        parent = Path(values["container"]) if create or move else source.parent
        name = values["name"] if create else source.name if move else values["value"]
        if not name or name in (".", "..") or "/" in name or ":" in name or "\0" in name:
            return None
        if not parent.is_absolute() or parent.is_symlink() or not parent.is_dir():
            return None
        target = parent / name
        if action_id == "set.file.name-extension":
            target = source.with_suffix("." + name)
        if not allowed(str(target)) or target.is_symlink() or target.exists():
            return None
        directory = identity(parent)
        if source is not None:
            if source.is_symlink() or not allowed(str(source)):
                return None
            previous = identity(source)

        def verified():
            try:
                if not allowed(str(target)) or identity(parent) != directory or target.is_symlink():
                    return False
                if create:
                    return target.is_file() if action_id == "script.make.file" else target.is_dir()
                return (
                    not source.exists() and not source.is_symlink() and identity(target) == previous
                )
            except (OSError, ValueError, BridgeError):
                return False

        return verified
    except (OSError, ValueError, KeyError, TypeError, BridgeError):
        return None


def duplicate_observer(value, scope):
    """Observe one new regular file next to the source. Never guess a copy suffix."""

    def stamp(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)

    def regular(folder, name):
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("not a file")
        return info

    def open_checked(folder, name, expected):
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
        stream = os.fdopen(fd, "rb")
        if stamp(os.fstat(fd)) != expected:
            stream.close()
            raise ValueError("file changed")
        return stream

    try:
        source = Path(value)
        parent = str(source.parent)
        scope.split(str(source))
        with scope.directory(parent) as folder:
            directory = stamp(os.fstat(folder))[:2]
            before = set(os.listdir(folder))
            original = stamp(regular(folder, source.name))
    except (OSError, ValueError, TypeError, BridgeError):
        return None

    def verify(reply):
        try:
            with scope.directory(parent) as folder:
                if stamp(os.fstat(folder))[:2] != directory:
                    return False
                after = set(os.listdir(folder))
                (name,) = after - before
                target = source.with_name(name)
                scope.split(str(target))
                info = regular(folder, name)
                copy = stamp(info)
                if info.st_nlink != 1 or copy[:2] == original[:2] or copy[2] != original[2]:
                    return False
                answer = reply.get("value")
                if isinstance(answer, dict) and "name" in answer and answer["name"] != name:
                    return False
                if isinstance(answer, str) and answer.startswith("/") and answer != str(target):
                    return False
                with (
                    open_checked(folder, source.name, original) as src,
                    open_checked(folder, name, copy) as dst,
                ):
                    left = original[2]
                    while left:
                        n = min(left, 1024 * 1024)
                        chunk = src.read(n)
                        if len(chunk) != n or chunk != dst.read(n):
                            return False
                        left -= n
                with scope.directory(parent) as current:
                    return (
                        stamp(os.fstat(current))[:2] == directory
                        and stamp(regular(current, source.name)) == original
                        and stamp(regular(current, name)) == copy
                        and set(os.listdir(current)) == after
                    )
        except (OSError, ValueError, TypeError, BridgeError):
            return False

    return verify
