from __future__ import annotations

import json
from typing import TYPE_CHECKING

from kirabridge.bridge_core.models import digest
from kirabridge.diagnostic_retention import AUDIT_FIELDS, EXPIRY_KIND, GENESIS, audit_record

if TYPE_CHECKING:
    from kirabridge.task_manager.store import Store


class AuditWriter:
    """Atomic events for callers which own no other database mutation."""

    def __init__(self, store):
        self.store = store

    def record(self, kind, metadata, principal="local", task_id=None):
        with self.store.transaction():
            self.store.audit(kind, principal, task_id, metadata)


class AuditReader:
    """Audit-table reads for the authenticated local operator application."""

    def __init__(self, store):
        self.store = store

    def protocol_page(self, after=0, before=0):
        condition, parameter = (
            ("seq>?", after) if after else ("seq<?", before) if before else ("seq>?", 0)
        )
        order = "ASC" if after else "DESC"
        rows = self.store.db.execute(
            f"SELECT * FROM audit WHERE {condition} AND ("
            "kind LIKE 'message.%' OR kind LIKE 'task.%' OR kind LIKE 'control.%' "
            "OR kind LIKE 'session.input.%' OR kind LIKE 'console.%' "
            "OR kind='connection.checked' OR kind='terminal.output' "
            "OR json_extract(metadata,'$.error_code') IS NOT NULL) "
            f"ORDER BY seq {order} LIMIT 100",
            (parameter,),
        ).fetchall()
        if not after:
            rows = list(reversed(rows))
        return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]

    def recent_connection_checks(self):
        rows = self.store.db.execute(
            # Match audit_kind_at's collation, then retain the exact event spelling.
            "SELECT at,principal,metadata FROM audit "
            "WHERE kind COLLATE NOCASE='connection.checked' AND kind='connection.checked' "
            "ORDER BY seq DESC LIMIT 50"
        )
        return [
            {"at": row["at"], "principal": row["principal"], **json.loads(row["metadata"])}
            for row in rows
        ]


def verify(store: Store) -> dict:
    previous, next_seq, count, expired = GENESIS, 1, 0, 0
    receipts: dict[int, list[list]] = {}
    rows = store.db.execute(
        f"SELECT {AUDIT_FIELDS},seq AS last_seq,NULL AS receipt_seq FROM audit_retained "
        "UNION ALL SELECT first_seq,NULL,NULL,NULL,NULL,NULL,previous,hash,last_seq,receipt_seq "
        "FROM diagnostic_archive_expired "
        "UNION ALL SELECT seq+1,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL "
        "FROM sqlite_sequence WHERE name='audit' ORDER BY seq"
    )
    head_seq = 0
    for row in rows:
        seq, last, receipt = row["seq"], row["last_seq"], row["receipt_seq"]
        if last is None:
            head_seq = seq - 1
            continue
        invalid = {"valid": False, "failed_sequence": seq}
        if seq != next_seq or row["previous"] != previous:
            return invalid
        if receipt is not None:
            if not seq <= last < receipt:
                return invalid
            receipts.setdefault(receipt, []).append([seq, last, previous, row["hash"]])
            expired += last - seq + 1
        else:
            try:
                record = audit_record(row)
                if digest(record) != row["hash"]:
                    return invalid
            except (TypeError, ValueError, RecursionError):
                return invalid
            if row["kind"] == EXPIRY_KIND:
                ranges = receipts.pop(seq, [])
                if not ranges or record["metadata"] != {
                    "records": sum(last - first + 1 for first, last, _, _ in ranges),
                    "ranges": len(ranges),
                    "ranges_sha256": digest(ranges),
                }:
                    return invalid
            count += 1
        previous, next_seq = row["hash"], last + 1
    if receipts or (head_seq != next_seq - 1):
        return {"valid": False, "failed_sequence": next_seq}
    result = {"valid": True, "records": count, "head": previous}
    if expired:
        result["expired_diagnostics"] = expired
    return result
