"""Bounded process metadata for cleanup of a session created by this host."""

from __future__ import annotations

import os
from time import monotonic
from typing import NamedTuple

from kirabridge.process_lifecycle import darwin_census_identity, darwin_pids


class DarwinMember(NamedTuple):
    pid: int
    uid: int
    group: int
    sid: int
    state: str
    birth: int


def _check_deadline(deadline):
    if monotonic() >= deadline:
        raise TimeoutError("Process census timed out")


def census(process, pin, timeout):
    deadline = monotonic() + timeout
    caller = os.getpid()
    ids = darwin_pids()
    seen = set()
    routes = []
    groups = set()
    member_count = 0
    for pid in ids:
        _check_deadline(deadline)
        if pid < 0 or pid in seen:
            raise ValueError("Duplicate or invalid process identity")
        seen.add(pid)
        if pid == 0:
            continue
        try:
            sid, group = os.getsid(pid), os.getpgid(pid)
        except ProcessLookupError:
            continue
        if pid == pin.sid and (process.returncode is not None or sid != pid or group != pid):
            raise ValueError("Reused session leader PID")
        if sid == pin.sid:
            groups.add(group)
            member_count += 1
            if member_count > 4096 or len(groups) > 128:
                raise ValueError("Owned session exceeds cleanup budget")
        routes.append((pid, sid, group))

    # A foreign SID can appear before the first member of its shared PGID.
    # Only unrelated processes may lack permission for PROC_PIDTBSDINFO.
    rows = []
    for pid, sid, group in routes:
        if pid != caller and sid != pin.sid and group not in groups:
            continue
        _check_deadline(deadline)
        uid, pgid, state, birth = darwin_census_identity(pid)
        if pgid != group or os.getsid(pid) != sid or os.getpgid(pid) != group:
            raise ValueError("Changing process membership")
        if pid == caller and (
            sid != os.getsid(0) or uid != os.geteuid() or group != os.getpgrp() or state == "Z"
        ):
            raise ValueError("Caller process census identity changed")
        if pid == pin.sid and process.returncode is not None:
            raise ValueError("Reused session leader PID")
        rows.append(DarwinMember(pid, uid, group, sid, state, birth))
    _check_deadline(deadline)
    return rows
