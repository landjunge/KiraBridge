"""Read-only process evidence for native KirOS sessions launched before PID receipts."""

import ctypes
import os
import sys
from pathlib import Path

from kirabridge.process_lifecycle import (
    boot_identity,
    darwin_pids,
    process_generation,
    same_generation,
)
from kirabridge.session_identity import ENVIRONMENT, SESSION_ID, credential_path


def _process_path(pid, libproc):
    buffer = ctypes.create_string_buffer(4096)
    if libproc.proc_pidpath(pid, buffer, len(buffer)) > 0:
        return Path(os.fsdecode(buffer.value))
    return None


def _session_marker(pid, libc):
    # KERN_PROCARGS2 stores argc, the executable path, argv, then environ.
    # Return only the session-file path, which is not the credential content.
    mib = (ctypes.c_int * 3)(1, 49, pid)
    size = ctypes.c_size_t()
    if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) or not 4 < size.value <= 1048576:
        return None
    data = ctypes.create_string_buffer(size.value)
    if libc.sysctl(mib, 3, data, ctypes.byref(size), None, 0):
        return None
    argc = int.from_bytes(data.raw[:4], sys.byteorder, signed=True)
    _, sep, tail = data.raw[4 : size.value].partition(b"\0")
    if not sep or not 0 < argc < 4096:
        return None
    fields = tail.lstrip(b"\0").split(b"\0")
    prefix = os.fsencode(ENVIRONMENT + "=")
    markers = [field[len(prefix) :] for field in fields[argc:] if field.startswith(prefix)]
    return markers[0] if len(markers) == 1 else None


def _installed_owner(path, releases):
    return (
        path is not None
        and len(path.parents) >= 6
        and path.parts[-5:] == ("native", "KirOS.app", "Contents", "MacOS", "KirOS")
        and path.parents[5] == releases
    )


def observe(data_dir, sessions):
    """Match a unique direct app child by its original session launch marker.

    Neither the registry nor host-session authority is modified. This evidence
    is limited to display and is never accepted for delivery or input.
    """
    if sys.platform != "darwin" or not sessions or not (boot := boot_identity()):
        return {}
    expected = {
        os.fsencode(credential_path(data_dir, session)): session
        for session in sessions
        if SESSION_ID.fullmatch(session)
    }
    # The standard installer keeps releases under the same Bridge data directory.
    releases = Path(data_dir) / "install" / "releases"
    libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
    libc = ctypes.CDLL(None)
    try:
        pids = darwin_pids()
    except (OSError, ValueError):
        return {}
    matches = {}
    owners = {}
    for pid in pids:
        row = process_generation(pid, boot)
        if not row or row["pgid"] != pid or row["ppid"] <= 1:
            continue
        parent = row["ppid"]
        if parent not in owners:
            owners[parent] = (
                process_generation(parent, boot)
                if _installed_owner(_process_path(parent, libproc), releases)
                else None
            )
        owner = owners[parent]
        if not owner:
            continue
        session = expected.get(_session_marker(pid, libc))
        if not session:
            continue
        current = process_generation(pid, boot)
        if not (
            same_generation(row, current)
            and current["ppid"] == parent
            and same_generation(owner, process_generation(parent, boot))
        ):
            continue
        matches.setdefault(session, []).append(row)
    return {session: rows[0] for session, rows in matches.items() if len(rows) == 1}
