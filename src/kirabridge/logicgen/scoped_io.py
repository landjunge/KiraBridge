"""Descriptor-relative file IO for connector-originated generation requests."""

from __future__ import annotations

import ctypes
import errno
import os
import shutil
import stat
import sys
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError
from kirabridge.filesystem_manager import PathScope

MAX_MIDI_BYTES = 16 * 1024 * 1024
MAX_BUNDLE_BYTES = 1024 * 1024 * 1024
MAX_BUNDLE_ITEMS = 16384
# Scope methods reject unsupported platforms before opening any descriptor.
# Keep the preview and bundled knowledge importable on a fresh Windows install.
if os.name == "posix":
    _DIR = os.O_DIRECTORY | os.O_NOFOLLOW
    _READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


@contextmanager
def _regular_reader(parent: int, name: str) -> Iterator:
    expected = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(expected.st_mode):
        raise BridgeError("path_denied", "Logic input must be a regular file")
    try:
        fd = os.open(name, _READ, dir_fd=parent)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BridgeError("path_denied", "Logic input became a symlink") from None
        raise
    with os.fdopen(fd, "rb") as reader:
        opened = os.fstat(reader.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(expected, opened):
            raise BridgeError("path_denied", "Logic input changed during open")
        yield reader


def read_midi(scope: PathScope, path: str) -> bytes:
    with scope.parent(path) as (parent, name), _regular_reader(parent, name) as reader:
        data = reader.read(MAX_MIDI_BYTES + 1)
    if len(data) > MAX_MIDI_BYTES:
        raise BridgeError("payload_limit", "Logic MIDI input exceeds 16 MiB")
    return data


def _copy_tree(
    source: int,
    destination: int,
    check_path: Callable[[Path], object] | None = None,
) -> None:
    remaining = MAX_BUNDLE_BYTES
    items = MAX_BUNDLE_ITEMS

    def copy(src: int, dst: int, relative: Path) -> None:
        nonlocal remaining, items
        for name in os.listdir(src):
            items -= 1
            if items < 0:
                raise BridgeError("payload_limit", "Logic bundle has too many members")
            member = relative / name
            if check_path is not None:
                check_path(member)
            info = os.stat(name, dir_fd=src, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                child_src = os.open(name, _DIR, dir_fd=src)
                try:
                    os.mkdir(name, mode=0o700, dir_fd=dst)
                    child_dst = os.open(name, _DIR, dir_fd=dst)
                    try:
                        copy(child_src, child_dst, member)
                    finally:
                        os.close(child_dst)
                finally:
                    os.close(child_src)
                continue
            with _regular_reader(src, name) as reader:
                fd = os.open(
                    name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dst
                )
                with os.fdopen(fd, "wb") as file:
                    while chunk := reader.read(min(1024 * 1024, remaining + 1)):
                        remaining -= len(chunk)
                        if remaining < 0:
                            raise BridgeError("payload_limit", "Logic bundle exceeds 1 GiB")
                        file.write(chunk)

    copy(source, destination, Path())


def _inside_directory(parent: int, ancestor: int) -> bool:
    expected = os.fstat(ancestor)
    current = os.dup(parent)
    try:
        while True:
            here = os.fstat(current)
            if os.path.samestat(here, expected):
                return True
            above = os.open("..", _DIR, dir_fd=current)
            os.close(current)
            current = above
            if os.path.samestat(here, os.fstat(current)):
                return False
    finally:
        os.close(current)


def snapshot_seed(scope: PathScope, path: str, scratch: Path, output_parent: int) -> None:
    """Copy the caller's authorized seed into private generator storage."""
    with scope.directory(path) as source:
        if _inside_directory(output_parent, source):
            raise BridgeError("path_denied", "Logic project target is inside its seed")
        scratch.mkdir(mode=0o700)
        destination = os.open(scratch, _DIR)
        try:
            _copy_tree(source, destination, lambda member: scope.split(str(Path(path) / member)))
        finally:
            os.close(destination)


def publish_bundle(project: Path, parent: int, name: str) -> None:
    """Stage at the scoped destination volume and publish the complete bundle atomically."""
    if sys.platform != "darwin":
        raise BridgeError("unsupported_platform", "Logic project publication requires macOS")
    stage = ".logicgen-stage-" + uuid.uuid4().hex
    os.mkdir(stage, mode=0o700, dir_fd=parent)
    published = False
    try:
        destination = os.open(stage, _DIR, dir_fd=parent)
        try:
            source = os.open(project, _DIR)
            try:
                _copy_tree(source, destination)
            finally:
                os.close(source)
            if not os.path.samestat(
                os.stat(stage, dir_fd=parent, follow_symlinks=False), os.fstat(destination)
            ):
                raise BridgeError("path_denied", "Logic staging directory was replaced")
            rename = ctypes.CDLL(None, use_errno=True).renameatx_np
            rename.argtypes = (
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_int,
                ctypes.c_char_p,
                ctypes.c_uint,
            )
            rename.restype = ctypes.c_int
            if rename(parent, os.fsencode(stage), parent, os.fsencode(name), 0x00000004):
                code = ctypes.get_errno()
                if code == errno.EEXIST:
                    raise BridgeError("already_exists", "Logic project target already exists")
                raise OSError(code, os.strerror(code), name)
            published = True
        finally:
            os.close(destination)
    finally:
        if not published:
            try:
                shutil.rmtree(stage, dir_fd=parent)
            except FileNotFoundError:
                pass
