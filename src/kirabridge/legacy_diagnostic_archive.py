"""Read and age out JSONL overflow segments written by pre-FIFO versions."""

from __future__ import annotations

import hashlib
import json
import re
import stat
import time

from kirabridge.audit_manager import verify
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.diagnostic_retention import ARCHIVE_MAX_AGE, GENESIS

ARCHIVE = "diagnostic-archive.jsonl"
ROTATED_KIND = "audit.diagnostic_archive_rotated"
EXPIRY_KIND = "audit.legacy_diagnostic_archive_expired"
ROTATED_NAME = re.compile(r"diagnostic-archive\.[0-9]{12,}\.jsonl")


def _failure():
    return BridgeError(
        "legacy_diagnostic_archive_invalid", "Legacy diagnostic archive did not match"
    )


def _expired(path, cutoff):
    if not stat.S_ISREG(path.lstat().st_mode):
        raise _failure()
    with path.open("rb") as handle:
        length = handle.seek(0, 2)
        handle.seek(max(0, length - 16384))
        tail = handle.read()
    if not tail:
        return False
    if not tail.endswith(b"\n"):
        raise _failure()
    return json.loads(tail.splitlines()[-1])["at"] <= cutoff


def _inspect(path):
    first = last = None
    checksum = hashlib.sha256()
    latest = float("-inf")
    with path.open("rb") as handle:
        for line in handle:
            checksum.update(line)
            record = json.loads(line)
            stated = record.pop("hash")
            if (
                not line.endswith(b"\n")
                or not record["kind"].startswith("diagnostic.")
                or digest(record) != stated
                or last
                and (record["seq"] != last["seq"] + 1 or record["previous"] != last["hash"])
            ):
                raise _failure()
            record["hash"] = stated
            first = first or record
            last = record
            latest = max(latest, record["at"])
    if first is None:
        raise _failure()
    return (
        {
            "segment": path.name,
            "segment_sha256": checksum.hexdigest(),
            "first_seq": first["seq"],
            "previous": first["previous"],
            "last_seq": last["seq"],
            "last_hash": last["hash"],
        },
        latest,
    )


def prune_legacy_archive(store, directory):
    """Commit an audit receipt before unlinking, then reconcile any interrupted unlink."""
    invalid = False
    invalid_record = (BridgeError, KeyError, TypeError, ValueError, RecursionError, OSError)
    with store.transaction():
        current = directory / ARCHIVE
        paths = sorted(
            path
            for path in directory.glob("diagnostic-archive.*.jsonl")
            if ROTATED_NAME.fullmatch(path.name)
        )
        if current.exists() or current.is_symlink():
            paths.append(current)
        cutoff = time.time() - ARCHIVE_MAX_AGE
        expired = []
        for path in paths:
            try:
                if _expired(path, cutoff):
                    expired.append(path)
            except invalid_record:
                invalid = True
        if not expired:
            if invalid:
                raise _failure()
            return
        if not verify(store)["valid"]:
            raise _failure()
        receipts = [
            (row["kind"], json.loads(row["metadata"]))
            for row in store.db.execute(
                "SELECT kind,metadata FROM audit WHERE kind IN (?,?)", (ROTATED_KIND, EXPIRY_KIND)
            )
        ]
        anchored = {(data.get("last_seq"), data.get("last_hash")) for _, data in receipts}
        planned = []
        for path in expired:
            try:
                segment, latest = _inspect(path)
                if latest > cutoff:
                    continue
                named = [data for _, data in receipts if data.get("segment") == path.name]
                start = segment["first_seq"] - 1, segment["previous"]
                if named:
                    valid = all(
                        data.get(key) == segment[key]
                        for data in named
                        for key in ("segment_sha256", "last_seq", "last_hash")
                    )
                else:
                    valid = start == (0, GENESIS) or start in anchored
                if not valid:
                    raise _failure()
            except invalid_record:
                invalid = True
                continue
            if (EXPIRY_KIND, segment) not in receipts:
                store.audit(EXPIRY_KIND, "local", None, segment)
            anchored.add((segment["last_seq"], segment["last_hash"]))
            planned.append((path, segment))
    with store.transaction():
        for path, segment in planned:
            try:
                if not path.exists() and not path.is_symlink():
                    continue
                if not stat.S_ISREG(path.lstat().st_mode) or _inspect(path)[0] != segment:
                    raise _failure()
                path.unlink()
            except invalid_record:
                invalid = True
    if invalid:
        raise _failure()
