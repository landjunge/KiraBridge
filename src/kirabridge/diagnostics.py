"""Bounded diagnostic metadata and reports in the existing audit chain."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

from kirabridge.bridge_core.models import BridgeError, canonical, digest
from kirabridge.diagnostic_retention import (
    ACTIVE_LIMIT,
    ARCHIVE_MAX_AGE,
    AUDIT_FIELDS,
    DIAGNOSTIC_KIND,
    archive_overflow,
    maintain_archive,
)
from kirabridge.legacy_diagnostic_archive import prune_legacy_archive
from kirabridge.task_manager.store import Store

RUNTIME_KEYS = (
    "instance_id",
    "version",
    "started_at",
    "config_sha256",
    "effective_config_sha256",
    "source_tree_sha256",
)
FIELDS = {
    "connection_id",
    "previous_connection_id",
    "peer_ref",
    "transport",
    "phase",
    "outcome",
    "error_code",
    "operation",
    "tool",
    "task_id",
    "workflow_id",
    "runtime",
    "previous_runtime",
    "config_changed",
    "source_changed",
    "effective_config_changed",
    "change_actor",
    "checks",
    "check_id",
    "observer",
    "notification_receipt",
    "external_tunnel",
}


def runtime_ref(runtime: dict) -> dict:
    return {k: runtime.get(k) for k in RUNTIME_KEYS}


def compact_checks(checks: list[dict]) -> list[dict]:
    return [
        {
            "kind": x.get("kind", "read_path"),
            "resource_ref": digest(x.get("path", x.get("operation", ""))),
            "ok": x["ok"],
            "code": x["code"],
        }
        for x in checks[:48]
    ]


class AuditObserver:
    def __init__(self, config, principal, runtime, store=None):
        self.config, self.principal, self.runtime = config, principal, runtime_ref(runtime)
        self.store, self.owned = store, store is None
        self.dropped = self.archived = 0
        self.maintenance_error = None

    @property
    def limit(self) -> int:
        return min(self.config.diagnostics.max_records, ACTIVE_LIMIT)

    def maintain(self) -> None:
        # Only the dispatcher schedules upkeep. A failed cleanup stays visible and
        # does not interrupt work dispatch or block the next retention attempt.
        try:
            self.archived += maintain_archive(self.store, self.limit)
            prune_legacy_archive(self.store, self.config.state_path)
        except Exception as error:
            self.maintenance_error = getattr(error, "code", "diagnostic_maintenance_failed")
        else:
            self.maintenance_error = None

    def status(self) -> dict:
        policy = self.config.diagnostics
        if self.store is None:
            self.store = Store(self.config.state_path / "bridge.sqlite3")
        count, today = self.store.db.execute(
            f"SELECT count(*),count(CASE WHEN at>=? THEN 1 END) FROM audit WHERE {DIAGNOSTIC_KIND}",
            (time.time() // 86400 * 86400,),
        ).fetchone()
        return {
            "recording": "available" if policy.enabled else "disabled",
            "records": count,
            "today": today,
            "max_records": self.limit,
            "dropped_by_this_observer": self.dropped,
            "archived_by_this_observer": self.archived,
            "archive_max_age_seconds": ARCHIVE_MAX_AGE,
            "maintenance_error": self.maintenance_error,
            "retention": "oldest first, archived for seven days with audit continuity",
        }

    def __call__(self, kind: str, metadata: dict, task_id: str | None = None) -> bool:
        # All callers are our components. Still discard unexpected fields, never
        # stringify exceptions, command lines, file contents, endpoints or prompts.
        try:
            if not re.fullmatch(r"[a-z_.]{1,64}", kind):
                return False
            if not self.config.diagnostics.enabled:
                return False
            if (
                kind == "connection"
                and metadata.get("routine_success") is True
                and metadata.get("phase") in {"call.started", "call.returned"}
                and task_id is None
                and metadata.get("error_code") is None
            ):
                return True
            data = {k: v for k, v in metadata.items() if k in FIELDS}
            data["runtime"] = self.runtime
            if isinstance(data.get("previous_runtime"), dict):
                data["previous_runtime"] = runtime_ref(data["previous_runtime"])
            for name in ["operation", "tool", "error_code"]:
                if name in data and not re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", str(data[name])):
                    data[name] = "unknown"
            if isinstance(data.get("checks"), list):
                data["checks"] = [
                    {k: v for k, v in check.items() if k in {"kind", "resource_ref", "ok", "code"}}
                    for check in data["checks"][:48]
                ]
            if len(canonical(data).encode()) > 4096:
                self.dropped += 1
                return False
            if self.store is None:
                self.store = Store(self.config.state_path / "bridge.sqlite3")
            with self.store.transaction():
                self.store.audit("diagnostic." + kind, self.principal, task_id, data)
                archived = archive_overflow(self.store.db, self.limit, time.time())
            self.archived += archived
            return True
        except Exception:
            # Logging failure must never turn a completed remote write into a retry.
            self.dropped += 1
            return False

    def close(self):
        if self.owned and self.store is not None:
            self.store.close()
            self.store = None


def task_report(bridge, principal: str, task_id: str) -> dict:
    bridge.security.principal(principal, "task.read")
    task = bridge.store.get(task_id, principal)
    preflight = bridge.store.db.execute(
        "SELECT seq,at,metadata FROM audit WHERE principal=? AND task_id=? "
        "AND kind='task.preflight' ORDER BY seq DESC LIMIT 1",
        (principal, task_id),
    ).fetchone()
    refs = bridge.store.db.execute(
        "SELECT seq,at,kind,metadata FROM audit_retained WHERE principal=? AND task_id=? "
        "AND kind LIKE 'diagnostic.%' ORDER BY seq DESC LIMIT 16",
        (principal, task_id),
    ).fetchall()
    trace = [
        {
            "audit_seq": r["seq"],
            "at": r["at"],
            "kind": r["kind"],
            "metadata": json.loads(r["metadata"]),
        }
        for r in refs
    ]
    connections = {r["metadata"].get("connection_id") for r in trace}
    connections.discard(None)
    if connections:
        ids = sorted(connections)[:4]
        markers = ",".join("?" for _ in ids)
        rows = bridge.store.db.execute(
            "SELECT seq,at,kind,metadata FROM audit_retained WHERE principal=? "
            "AND kind='diagnostic.connection' "
            f"AND json_extract(metadata,'$.connection_id') IN ({markers}) "
            "AND (json_extract(metadata,'$.phase') NOT LIKE 'call.%' OR task_id=?) "
            "ORDER BY seq LIMIT 16",
            (principal, *ids, task_id),
        ).fetchall()
        trace = [
            {
                "audit_seq": r["seq"],
                "at": r["at"],
                "kind": r["kind"],
                "metadata": json.loads(r["metadata"]),
            }
            for r in rows
        ]
    trace = [
        {
            "audit_seq": r["audit_seq"],
            "at": r["at"],
            **{
                key: r["metadata"].get(key)
                for key in (
                    "connection_id",
                    "previous_connection_id",
                    "phase",
                    "error_code",
                    "notification_receipt",
                    "external_tunnel",
                )
                if key in r["metadata"]
            },
        }
        for r in trace
    ]
    execution = json.loads(preflight["metadata"]) if preflight else None
    code = (task["error"] or {}).get("code")
    if (
        code is None
        and task["state"] == "failed"
        and (task["result"] or {}).get("scope") == "workflow_operation_rejected"
        and task["evidence"].get("rejected") is True
    ):
        # Workflow rejections preserve the existing result contract rather than
        # populating the exception column. Read only the bounded technical code,
        # never context, exception messages or arbitrary nested agent results.
        candidate = task["evidence"].get("error_code")
        code = (
            candidate
            if type(candidate) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,79}", candidate)
            else "workflow_rejected"
        )
    return {
        "schema": "1",
        "diagnostic_id": "task-" + digest([principal, task_id])[:24],
        "task_id": task_id,
        "at": time.time(),
        "operation": task["operation"],
        "error_code": code or ("outcome_unknown" if task["state"] == "unknown" else None),
        "state": task["state"],
        "accepted": task["accepted"] is not None,
        "accepted_at": task["accepted"],
        "started": task["started"] is not None,
        "started_at": task["started"],
        "finished_at": task["finished"],
        "created_at": task["created"],
        "completed": task["state"] == "completed",
        "receipt": task["receipt"],
        "execution_runtime": execution.get("runtime")
        if execution
        else "unknown; no execution-runtime record",
        "reader_runtime": runtime_ref(bridge.runtime),
        "preflight": execution,
        "connection_evidence": trace,
        "external_tunnel_lifecycle": "unknown; not observed by task dispatcher",
        "automatic_retry": False,
        "safe_to_retry_proven_before_start": bool(task["evidence"].get("safe_to_retry")),
        "guidance": "Read original task/events first. Do not repeat an unknown write. "
        "For denials, correct explicit policy or use file tools; no interpreter workaround.",
        "storage": bridge.diagnostics.status(),
    }


def rejection_report(
    runtime: dict, operation: str, code: str, task_id=None, workflow_id=None
) -> dict:
    return {
        "schema": "1",
        "diagnostic_id": "rejection-"
        + digest([runtime.get("instance_id"), task_id, workflow_id, operation, code])[:24],
        "task_id": task_id,
        "workflow_id": workflow_id,
        "at": time.time(),
        "operation": operation if re.fullmatch(r"[a-z_.]{1,80}", operation) else "unknown",
        "error_code": code,
        "state": "not_submitted",
        "accepted": False,
        "started": False,
        "completed": False,
        "execution_runtime": "unknown; execution did not start",
        "reader_runtime": runtime_ref(runtime),
        "automatic_retry": False,
        "external_tunnel_lifecycle": "unknown",
    }


def export_audit(store: Store, destination: Path, after: int = 0, limit: int = 500) -> dict:
    """Export original records and any expiry proofs in one bounded snapshot."""
    from kirabridge.local_runtime import write_private

    if after < 0 or not 1 <= limit <= 1000:
        raise BridgeError("invalid_cursor", "Use nonnegative cursor and limit1..1000")
    records, expired_ranges = [], []
    size = 0
    next_cursor = after
    for row in store.db.execute(
        f"SELECT {AUDIT_FIELDS},NULL AS last_seq,NULL AS receipt_seq "
        "FROM audit_retained WHERE seq>? "
        "UNION ALL SELECT first_seq,NULL,NULL,NULL,NULL,NULL,previous,hash,last_seq,receipt_seq "
        "FROM diagnostic_archive_expired WHERE last_seq>? ORDER BY seq LIMIT ?",
        (after, after, limit),
    ):
        if row["receipt_seq"] is None:
            record = {key: row[key] for key in AUDIT_FIELDS.split(",")}
            record["metadata"] = json.loads(record["metadata"])
            target, cursor = records, row["seq"]
        else:
            record = {
                "first_seq": row["seq"],
                **{key: row[key] for key in ("last_seq", "previous", "hash", "receipt_seq")},
            }
            target, cursor = expired_ranges, row["last_seq"]
        size += len(canonical(record).encode())
        if size > 1000000:
            if next_cursor == after:
                raise BridgeError(
                    "audit_record_limit", "One historical record exceeds export limit"
                )
            break
        target.append(record)
        next_cursor = cursor
    result = {
        "schema": "1",
        "after": after,
        "next_cursor": next_cursor,
        "records": records,
        "expired_ranges": expired_ranges,
        "retention": "available audit records and expired diagnostic proofs",
    }
    write_private(destination, canonical(result) + "\n")
    return {
        "exported_records": len(records),
        "exported_expired_ranges": len(expired_ranges),
        "next_cursor": next_cursor,
        "bytes_bounded": True,
        "database_pruned": False,
    }
