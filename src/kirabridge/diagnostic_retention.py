"""FIFO retention inside the private, transactional audit store."""

from __future__ import annotations

import json
import time

from kirabridge.bridge_core.models import BridgeError, digest

ACTIVE_LIMIT = 5000
ARCHIVE_MAX_AGE = 7 * 86400
DIAGNOSTIC_KIND = "kind GLOB 'diagnostic.*'"
EXPIRY_KIND = "audit.diagnostic_archive_expired"
GENESIS = "0" * 64
AUDIT_FIELDS = "seq,at,kind,principal,task_id,metadata,previous,hash"


def install_schema(db):
    db.execute(
        "CREATE TABLE IF NOT EXISTS diagnostic_archive ("
        "seq INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, principal TEXT NOT NULL, "
        "task_id TEXT, metadata TEXT NOT NULL, previous TEXT NOT NULL, hash TEXT NOT NULL, "
        f"archived_at REAL NOT NULL, CHECK({DIAGNOSTIC_KIND}))"
    )
    db.execute(
        "CREATE TABLE IF NOT EXISTS diagnostic_archive_expired ("
        "first_seq INTEGER PRIMARY KEY, last_seq INTEGER NOT NULL UNIQUE, "
        "previous TEXT NOT NULL, hash TEXT NOT NULL, "
        "receipt_seq INTEGER NOT NULL REFERENCES audit(seq))"
    )
    db.execute(
        "CREATE INDEX IF NOT EXISTS diagnostic_archive_age ON diagnostic_archive(archived_at)"
    )
    db.execute(f"CREATE INDEX IF NOT EXISTS diagnostic_fifo ON audit(seq) WHERE {DIAGNOSTIC_KIND}")
    db.execute(
        f"CREATE VIEW IF NOT EXISTS audit_retained AS SELECT {AUDIT_FIELDS} FROM audit "
        f"UNION ALL SELECT {AUDIT_FIELDS} FROM diagnostic_archive"
    )


def archive_overflow(db, limit: int, now: float) -> int:
    """The caller holds the write lock through the durable commit of copy and removal."""
    boundary = db.execute(
        f"SELECT seq FROM audit WHERE {DIAGNOSTIC_KIND} ORDER BY seq DESC LIMIT 1 OFFSET ?",
        (limit,),
    ).fetchone()
    if boundary is None:
        return 0
    predicate = f"{DIAGNOSTIC_KIND} AND seq<=?"
    copied = db.execute(
        f"INSERT INTO diagnostic_archive({AUDIT_FIELDS},archived_at) "
        f"SELECT {AUDIT_FIELDS},? FROM audit WHERE {predicate}",
        (now, boundary[0]),
    ).rowcount
    # Read back the original sequence, hashes and payload before removing any active row.
    if db.execute(
        "SELECT 1 FROM audit AS active LEFT JOIN diagnostic_archive AS saved USING(seq) "
        f"WHERE active.{DIAGNOSTIC_KIND} AND active.seq<=? AND (saved.seq IS NULL OR "
        "(saved.at,saved.kind,saved.principal,saved.task_id,saved.metadata,saved.previous,saved.hash)"
        " IS NOT (active.at,active.kind,active.principal,active.task_id,active.metadata,"
        "active.previous,active.hash)) LIMIT 1",
        (boundary[0],),
    ).fetchone():
        raise BridgeError("diagnostic_archive_unconfirmed", "Diagnostic archive copy did not match")
    removed = db.execute(f"DELETE FROM audit WHERE {predicate}", (boundary[0],)).rowcount
    if removed != copied:
        raise BridgeError("diagnostic_archive_conflict", "Active diagnostics changed during copy")
    return removed


def audit_record(row):
    """Exact input to the original audit hash, which excludes the SQLite sequence."""
    return {
        "at": row["at"],
        "kind": row["kind"],
        "principal": row["principal"],
        "task_id": row["task_id"],
        "metadata": json.loads(row["metadata"]),
        "previous": row["previous"],
    }


def _boundary(db, seq, side):
    if seq == 0:
        return GENESIS
    field, edge = ("hash", "last_seq") if side == "before" else ("previous", "first_seq")
    matches = db.execute(
        f"SELECT {field} FROM audit_retained WHERE seq=? UNION ALL "
        f"SELECT {field} FROM diagnostic_archive_expired WHERE {edge}=?",
        (seq, seq),
    ).fetchall()
    return matches[0][0] if len(matches) == 1 else None


def expire_archive(store, now: float) -> int:
    """Replace expired payloads with ranges committed by an ordinary audit entry."""
    db = store.db
    cutoff = now - ARCHIVE_MAX_AGE
    ranges = []
    count = 0
    for row in db.execute(
        f"SELECT {AUDIT_FIELDS} FROM diagnostic_archive WHERE archived_at<=? ORDER BY seq",
        (cutoff,),
    ):
        seq, previous, stated = row["seq"], row["previous"], row["hash"]
        if not row["kind"].startswith("diagnostic.") or digest(audit_record(row)) != stated:
            raise BridgeError(
                "diagnostic_archive_invalid", "Archived diagnostic hash did not match"
            )
        if ranges and ranges[-1][1] == seq - 1:
            if previous != ranges[-1][3]:
                raise BridgeError(
                    "diagnostic_archive_invalid", "Archived diagnostic chain is broken"
                )
            ranges[-1][1], ranges[-1][3] = seq, stated
        else:
            ranges.append([seq, seq, previous, stated])
        count += 1
    if not ranges:
        return 0
    for first, last, previous, stated in ranges:
        if (
            _boundary(db, first - 1, "before") != previous
            or _boundary(db, last + 1, "after") != stated
        ):
            raise BridgeError(
                "diagnostic_archive_invalid", "Archive no longer matches the audit chain"
            )
    store.audit(
        EXPIRY_KIND,
        "local",
        None,
        {"records": count, "ranges": len(ranges), "ranges_sha256": digest(ranges)},
    )
    receipt = db.execute("SELECT MAX(seq) FROM audit").fetchone()[0]
    db.executemany(
        "INSERT INTO diagnostic_archive_expired(first_seq,last_seq,previous,hash,receipt_seq) "
        "VALUES(?,?,?,?,?)",
        ((*entry, receipt) for entry in ranges),
    )
    if (
        db.execute("DELETE FROM diagnostic_archive WHERE archived_at<=?", (cutoff,)).rowcount
        != count
    ):
        raise BridgeError("diagnostic_archive_conflict", "Archive changed during expiry")
    return count


def maintain_archive(store, limit: int) -> int:
    with store.transaction():
        now = time.time()
        archived = archive_overflow(store.db, limit, now)
    with store.transaction():
        expire_archive(store, now)
    return archived
