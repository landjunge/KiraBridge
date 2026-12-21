"""Durable owner-scoped completion outbox; client receipt is not assistant wake-up."""

from __future__ import annotations

import asyncio
import json
import re
import time
import uuid

from kirabridge.bridge_core.models import BridgeError, canonical, digest

# Watch targets nobody ever acknowledges; their notices are marked acknowledged after a day.
ORPHAN_TARGETS = ("default", "ki-gesamtabschluss-watch")
ORPHAN_AFTER = 24 * 3600
ACKED_KEEP = 7 * 24 * 3600
MAINTENANCE_EVERY = 600
MAINTENANCE_BATCH = 200
TERMINAL = {"completed", "failed", "cancelled", "unknown", "blocked"}
SOURCE_CAPABILITIES = {
    "task": "task.read",
    "message": "message.read",
    "team": "team.read",
}
SCHEMA = (
    "CREATE TABLE IF NOT EXISTS message_completion_routes ("
    "message_id TEXT PRIMARY KEY REFERENCES messages(id), target TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS completion_routes ("
    "task_id TEXT PRIMARY KEY REFERENCES tasks(id), target TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS completion_notices ("
    "seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL, "
    "principal TEXT NOT NULL, target TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL, "
    "event_seq INTEGER NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL, "
    "receipt TEXT, delivered REAL, acknowledged REAL, UNIQUE(source,event_seq))",
    "CREATE INDEX IF NOT EXISTS completion_inbox ON "
    "completion_notices(principal,target,acknowledged,seq)",
)


def valid_target(target):
    if not isinstance(target, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", target):
        raise BridgeError("invalid_completion_target", "Use a stable opaque completion target")
    return target


def completion_capability(source):
    try:
        return SOURCE_CAPABILITIES[source]
    except KeyError:
        raise BridgeError("capability_denied", "Unknown completion source") from None


def find_evidence(value, key, depth=0):
    if isinstance(value, str) and len(value) <= 65536:
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if depth > 8 or not isinstance(value, dict):
        return None
    if key in value and value[key] is not None:
        return value[key]
    for nested in ("evidence", "last_observation", "result", "agent_result"):
        found = find_evidence(value.get(nested), key, depth + 1)
        if found is not None:
            return found
    return None


def completion_payload(task, event_seq, *, source="task"):
    evidence = {"result": task.get("result"), "evidence": task.get("evidence", {})}
    state = task["state"]
    error = task.get("error") or {}
    code = error.get("code")
    kind = error.get("kind")  # normalized at the task; older rows fall back to the evidence scan
    timed_out = (
        find_evidence(evidence, "timed_out") is True
        or code in {"agent_timeout", "command_timeout"}
        or kind == "timeout"
    )
    terminated = find_evidence(evidence, "terminated") is True
    provider = find_evidence(evidence, "provider_error")
    # Only the adapter's explicit structured code is evidence. Never inspect text
    # for words such as quota, credit, 429, billing, limit or payment.
    provider_category = provider.get("category") if isinstance(provider, dict) else None
    outcome = {
        "completed": "success",
        "cancelled": "cancelled",
        "unknown": "unknown",
        "failed": "error",
        "blocked": "blocked",
    }[state]
    if state != "completed":
        if timed_out:
            outcome = "timeout"
        elif terminated:
            outcome = "cancelled"
        elif provider_category in {"quota_exhausted", "rate_limit", "authentication", "provider"}:
            outcome = "provider_error"
    result = task.get("result") or {}
    text = result.get("final_message") or result.get("text") or result.get("stdout") or ""
    preview = " ".join(text.split())[:320] if isinstance(text, str) else ""
    exit_code = find_evidence(evidence, "exit_code")
    payload = {
        "task_id": task["id"],
        "parent_id": task.get("parent_id"),
        "session_id": find_evidence(evidence, "session_id"),
        "agent": task.get("agent"),
        "process_id": find_evidence(evidence, "pid"),
        "attempt": task.get("attempt"),
        "completion_basis": (task.get("evidence") or {}).get("source", "recorded_execution_event"),
        "source": source,
        "state": state,
        "outcome": outcome,
        "execution_outcome_unknown": state == "unknown",
        "error_code": code,
        "error_kind": kind,
        "provider_error": provider,
        "quota_diagnosis": "evidenced"
        if provider_category == "quota_exhausted"
        else "not_established",
        "exit_code": exit_code,
        "summary": f"{task['operation']}: {outcome}"
        + (f" (exit {exit_code})" if exit_code is not None else "")
        + (f". {preview}" if preview else ""),
        "observed_at": task["updated"],
        "finished_at": task.get("finished"),
        "event_seq": event_seq,
        "evidence_refs": {"task_get": task["id"], "task_events_after": event_seq - 1}
        if source == "task"
        else {"message_get": task["message_id"]},
    }
    decision = (task.get("evidence") or {}).get("routing_decision")
    if isinstance(decision, dict) and decision.get("schema") == "bigplan.cli-decision.v1":
        # Native router metadata only. Never derive settings from model prose or
        # expose task prompts, access records, executable paths or credentials.
        payload["routing"] = {
            key: decision[key]
            for key in (
                "cli",
                "model",
                "effort",
                "effective_model",
                "effective_effort",
                "effective_model_status",
                "model_evidence_source",
                "model_matches_requested_id",
                "matrix_sha256",
                "thread_desk",
            )
            if key in decision
        }
    scope = result.get("scope")
    if scope in ("visible_input_delivery", "native_input_delivery"):
        submitted = state == "completed"
        acknowledged = (
            submitted
            and scope == "visible_input_delivery"
            and result.get("agent_confirmed") is True
        )
        payload.update(
            outcome="submitted" if submitted else outcome,
            completion_scope=scope,
            input_submitted=submitted if submitted else None,
            agent_confirmed=acknowledged,
            agent_work_completion_verified=False,
            request_reply_satisfied=False,
            summary=(
                "Recipient acknowledged the message. Reply unconfirmed."
                if acknowledged
                else "Message text submitted. Agent acknowledgement and reply unconfirmed."
                if submitted
                else "Input delivery, agent acknowledgement and reply unconfirmed."
            ),
        )
    if state == "completed" and result.get("scope") == "local_agent_turn":
        payload.update(
            completion_scope="local_agent_turn",
            reply_source=result.get("reply_source", "bound_local_codex_rollout"),
            agent_confirmed=False,
            agent_turn_completed=True,
            agent_work_completion_verified=False,
            project_completion_verified=False,
            request_reply_satisfied=True,
            summary=(
                "Agent reply observed in the bound local Codex protocol; "
                "mailbox acknowledgement unconfirmed"
            ),
        )
    return payload


def record_notice(store, principal, target, source, source_id, event_seq, payload):
    """Caller owns transaction: outcome and notice commit together or neither does.

    With ``hooks.completion_notices`` off nothing is recorded; the outcome stands alone.
    """
    if not getattr(store, "completion_notices_enabled", True):
        return
    notice_id = f"completion-{source}-{event_seq}"
    store.db.execute(
        "INSERT INTO completion_notices"
        "(id,principal,target,source,source_id,event_seq,payload,created) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (
            notice_id,
            principal,
            target,
            source,
            source_id,
            event_seq,
            canonical(payload),
            time.time(),
        ),
    )
    store.audit(
        "completion.recorded",
        principal,
        source_id if source == "task" else None,
        {"notice_id": notice_id, "source": source, "content_sha256": digest(payload)},
    )


def codex_push_target(store, task_id):
    row = store.db.execute(
        "SELECT target FROM completion_routes WHERE task_id=?", (task_id,)
    ).fetchone()
    return row[0] if row and re.fullmatch(r"push:sub_[0-9a-f]{64}", row[0]) else None


def _matches_progress(store, task_id, target, binding, step=None):
    rows = store.db.execute(
        "SELECT payload FROM completion_notices WHERE source='task' AND source_id=? AND target=?",
        (task_id, target),
    )
    for row in rows:
        prior = json.loads(row[0])
        if prior.get("phase") == "progress" and (
            prior.get("turn_ref") != binding or prior.get("step") == step
        ):
            return False
    return True


def record_codex_progress(store, task, event_seq):
    """Same transaction, task owner, verified push target and archive as the final result."""
    ev = task["evidence"]
    target = codex_push_target(store, task["id"])
    if (
        not target
        or task["operation"] != "agent.execute"
        or task["agent"] != "codex"
        or task["state"] != "running"
        or ev.get("handoff_id") != task["id"]
        or ev.get("milestone") not in ("plan_changed", "blocked", "check_passed")
        or type(ev.get("step")) is not int
        or not 1 <= ev["step"] <= 99
    ):
        return
    if ev.get("execution_id") == task["id"]:
        binding = digest(["managed_codex_exec", ev["session_id"], task["id"]])
    else:
        binding = digest([ev["session_id"], ev["turn_id"]])
    if not _matches_progress(store, task["id"], target, binding, ev["step"]):
        return
    record_notice(
        store,
        task["principal"],
        target,
        "task",
        task["id"],
        event_seq,
        {
            "task_id": task["id"],
            "agent": "codex",
            "phase": "progress",
            "state": "running",
            "agent_turn_completed": False,
            "milestone": ev["milestone"],
            "step": ev["step"],
            "turn_ref": binding,
            "event_seq": event_seq,
            "observed_at": task["updated"],
            "summary": f"Codex step {ev['step']}: {ev['milestone']}",
        },
    )


def _submitted_codex_thread(store, task):
    # A final may arrive without any progress marker. Use the independent
    # pre-Return cursor persisted by this handoff, never the latest open CLI.
    row = store.db.execute(
        "SELECT json_extract(e.evidence,'$.local_reply_observer.cursor.thread_id') "
        "FROM visible_handoffs h JOIN visible_handoff_events e ON e.id=h.id "
        "WHERE h.id=? AND h.principal=? AND h.target='codex' AND e.state='inserted' "
        "AND json_extract(e.evidence,'$.local_reply_observer.state')='ready' "
        "ORDER BY e.seq LIMIT 1",
        (task["id"], task["principal"]),
    ).fetchone()
    return row[0] if row else None


def record_task_completion(store, task_id, event_seq):
    task = store.get(task_id, resolve_output=False)
    route = store.db.execute(
        "SELECT target FROM completion_routes WHERE task_id=?", (task_id,)
    ).fetchone()
    payload = completion_payload(task, event_seq)
    if task["agent"] == "codex" and codex_push_target(store, task_id):
        # A delivery receipt or arbitrary terminal output is never a Codex result.
        ev = task["evidence"]
        thread = (ev.get("protocol_binding") or {}).get("thread_id")
        binding = digest([thread, ev.get("turn_id")])
        verified = bool(
            task["state"] == "completed"
            and ev.get("handoff_id") == task_id
            and ev.get("completion_scope") == "local_agent_turn"
            and ev.get("user_item_id")
            and _matches_progress(store, task_id, route[0], binding)
            and thread
            and (
                ev.get("route") != "existing_visible_terminal"
                or thread == _submitted_codex_thread(store, task)
            )
            and ev.get("turn_id")
            and ev.get("reply_source") == "bound_local_codex_rollout"
            and ev.get("process_writer_verified") is True
            and ev.get("task_complete_observed") is True
            and ev.get("final_item_id")
        )
        if ev.get("reply_source") == "managed_codex_exec":
            binding = digest(["managed_codex_exec", ev.get("session_id"), task_id])
            verified = bool(
                task["state"] == "completed"
                and task["operation"] == "agent.execute"
                and ev.get("adapter") == "codex"
                and ev.get("session_id")
                and ev.get("execution_id") == ev.get("handoff_id") == task_id
                and ev.get("completion_scope") == "local_agent_turn"
                and ev.get("turn_completed") is True
                and ev.get("turn_failed") is False
                and ev.get("timed_out") is False
                and ev.get("terminated") is False
                and ev.get("exit_code") == 0
                and ev.get("pid")
                and ev.get("final_item_id")
                and _matches_progress(store, task_id, route[0], binding)
            )
        payload.update(
            phase="final" if verified else "unconfirmed",
            agent_turn_completed=verified,
            request_reply_satisfied=verified,
            summary="Codex result available via task_get"
            if verified
            else "Codex turn completion unconfirmed",
        )
        if verified:
            # A later reconciliation can have a new event sequence. The
            # immutable task still has only one verified final, even after
            # an intervening status notice. Caller owns the transaction.
            if store.db.execute(
                "SELECT 1 FROM completion_notices WHERE source='task' AND source_id=? "
                "AND target=? AND json_extract(payload,'$.phase')='final' LIMIT 1",
                (task_id, route[0]),
            ).fetchone():
                return
            payload["turn_ref"] = binding
        elif task["state"] == "completed":
            payload["outcome"] = "unconfirmed"
    previous = store.db.execute(
        "SELECT id,payload FROM completion_notices WHERE source='task' AND source_id=? "
        "AND json_extract(payload,'$.phase') IS NOT 'progress' ORDER BY seq DESC LIMIT 1",
        (task_id,),
    ).fetchone()
    if previous:
        prior = json.loads(previous["payload"])
        payload["supersedes"] = previous["id"]
        payload["session_id"] = payload["session_id"] or prior.get("session_id")
    record_notice(
        store,
        task["principal"],
        route[0] if route else "default",
        "task",
        task_id,
        event_seq,
        payload,
    )


class CompletionManager:
    def __init__(self, store, security):
        self.store, self.security = store, security
        self._next_maintenance = time.monotonic() + 60

    def maintain(self):
        """Tidy in small batches: acknowledged notices go 7 days after acknowledgement,
        stale orphan-watch notices are marked acknowledged first. Never deletes unacknowledged."""
        now = time.time()
        marks = ",".join("?" for _ in ORPHAN_TARGETS)
        with self.store.transaction():
            ids = [
                row[0]
                for row in self.store.db.execute(
                    "SELECT id FROM completion_notices WHERE acknowledged IS NULL "
                    "AND source!='team' AND target IN (" + marks + ") AND created<? LIMIT ?",
                    (*ORPHAN_TARGETS, now - ORPHAN_AFTER, MAINTENANCE_BATCH),
                )
            ]
            if ids:
                self.store.db.executemany(
                    "UPDATE completion_notices SET acknowledged=? WHERE id=? "
                    "AND acknowledged IS NULL",
                    [(now, i) for i in ids],
                )
                self.store.audit(
                    "completion.auto_acknowledged",
                    "service",
                    None,
                    {"count": len(ids), "targets": list(ORPHAN_TARGETS), "after_s": ORPHAN_AFTER},
                )
            self.store.db.execute(
                "DELETE FROM completion_notices WHERE id IN (SELECT id FROM completion_notices n "
                "WHERE acknowledged IS NOT NULL AND acknowledged<? "
                "AND NOT EXISTS (SELECT 1 FROM team_coordinator_resumes r WHERE r.notice_id=n.id) "
                "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE h.queue_id='completions' "
                "AND h.item_id=n.id) LIMIT ?)",
                (now - ACKED_KEEP, MAINTENANCE_BATCH),
            )

    def _policy(self, principal, source):
        self.security.principal(principal, completion_capability(source))

    def receive(self, principal, target="default", limit=20, source_id=None):
        valid_target(target)
        if time.monotonic() >= self._next_maintenance:
            self._next_maintenance = time.monotonic() + MAINTENANCE_EVERY
            try:
                self.maintain()
            except Exception:  # housekeeping must never block a receive
                pass
        if not 1 <= limit <= 50:
            raise BridgeError("invalid_limit", "Use limit 1..50")
        if source_id is not None:
            if not isinstance(source_id, str) or not re.fullmatch(
                r"[A-Za-z0-9_.-]{1,128}", source_id
            ):
                raise BridgeError("invalid_arguments", "Completion source id is invalid")
        policy = self.security.principal(principal)
        sources = [
            source for source, cap in SOURCE_CAPABILITIES.items() if cap in policy.capabilities
        ]
        if not sources:
            raise BridgeError(
                "capability_denied", "Own task.read, message.read or team.read required"
            )
        allowed = tuple(source if source in sources else "-" for source in SOURCE_CAPABILITIES)
        marks = ",".join("?" for _ in allowed)
        source_filter = " AND source_id=?" if source_id is not None else ""
        eligible_where = (
            "principal=? AND target=?" + source_filter + " AND acknowledged IS NULL "
            "AND source IN (" + marks + ") AND NOT EXISTS ("
            "SELECT 1 FROM queue_holds h WHERE h.queue_id='completions' "
            "AND h.item_id=completion_notices.id)"
        )
        eligible_params = [principal, target]
        if source_id is not None:
            # A known source is readable even when older unacked notices fill the inbox.
            eligible_params.append(source_id)
        eligible_params.extend(allowed)
        notices = []
        if self.store.db.execute(
            "SELECT 1 FROM completion_notices WHERE " + eligible_where + " LIMIT 1",
            eligible_params,
        ).fetchone():
            # Empty inbox polls are read-only. If data is present, re-read it under
            # the write lock before setting receipts or recording delivery evidence.
            with self.store.transaction():
                rows = self.store.db.execute(
                    "SELECT * FROM completion_notices WHERE "
                    + eligible_where
                    + " ORDER BY seq DESC LIMIT ?",
                    (*eligible_params, limit),
                ).fetchall()
                for row in rows:
                    receipt, delivered = row["receipt"], row["delivered"]
                    if receipt is None:
                        receipt, delivered = str(uuid.uuid4()), time.time()
                        self.store.db.execute(
                            "UPDATE completion_notices SET receipt=?,delivered=? WHERE id=?",
                            (receipt, delivered, row["id"]),
                        )
                        self.store.audit(
                            "completion.returned_to_client",
                            principal,
                            None,
                            {"notice_id": row["id"]},
                        )
                    notices.append(
                        {
                            "id": row["id"],
                            "seq": row["seq"],
                            "target": target,
                            "receipt": receipt,
                            "returned_at": delivered,
                            "payload": json.loads(row["payload"]),
                        }
                    )
        return {
            "notices": notices,
            "delivery_scope": "tool_response_to_client",
            "assistant_awakened": False,
            "chatgpt_chat_delivery": "unverified",
        }

    async def wait(self, principal, target="default", limit=20, wait_seconds=20, source_id=None):
        if not 0 <= wait_seconds <= 20:
            raise BridgeError("invalid_wait", "Completion wait is bounded to 20 seconds per call")
        deadline = asyncio.get_running_loop().time() + wait_seconds
        while True:
            value = self.receive(principal, target, limit, source_id)
            remaining = deadline - asyncio.get_running_loop().time()
            if value["notices"] or remaining <= 0:
                return value
            # Also observes commits by another process; no task-status requests.
            await asyncio.sleep(min(0.1, remaining))

    def ack(self, principal, notice_id, receipt):
        with self.store.transaction():
            row = self.store.db.execute(
                "SELECT * FROM completion_notices WHERE id=? AND principal=?",
                (notice_id, principal),
            ).fetchone()
            if row is None:
                raise BridgeError("not_found", "Completion not found")
            self._policy(principal, row["source"])
            if not row["receipt"] or receipt != row["receipt"]:
                raise BridgeError("receipt_conflict", "Matching completion receipt required")
            acknowledged = row["acknowledged"]
            if acknowledged is None:
                acknowledged = time.time()
                self.store.db.execute(
                    "UPDATE completion_notices SET acknowledged=? WHERE id=?",
                    (acknowledged, notice_id),
                )
                self.store.audit(
                    "completion.consumer_acknowledged", principal, None, {"notice_id": notice_id}
                )
        return {
            "id": notice_id,
            "acknowledged": acknowledged,
            "ack_scope": "consumer_processed",
            "chatgpt_chat_delivery": "unverified",
        }

    def ack_all(self, principal, before_seq, target="default"):
        """Mark the caller's OWN unacknowledged notices up to `before_seq` as acknowledged.

        One step for a large backlog. Nothing is deleted, no limit applies, receipts are not
        required (this is an explicit consumer decision, audited with the count). Only notices
        of the calling principal and of sources its capabilities allow are touched.
        """
        valid_target(target)
        if type(before_seq) is not int or before_seq < 0:
            raise BridgeError("invalid_arguments", "before_seq must be a nonnegative integer")
        policy = self.security.principal(principal)
        allowed = [
            source for source, cap in SOURCE_CAPABILITIES.items() if cap in policy.capabilities
        ]
        if not allowed:
            raise BridgeError(
                "capability_denied", "Own task.read, message.read or team.read required"
            )
        marks = ",".join("?" for _ in allowed)
        now = time.time()
        with self.store.transaction():
            count = self.store.db.execute(
                "UPDATE completion_notices SET acknowledged=? WHERE principal=? AND target=? "
                "AND seq<=? AND acknowledged IS NULL AND source IN (" + marks + ") "
                "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE h.queue_id='completions' "
                "AND h.item_id=completion_notices.id)",
                (now, principal, target, before_seq, *allowed),
            ).rowcount
            self.store.audit(
                "completion.bulk_acknowledged",
                principal,
                None,
                {"target": target, "before_seq": before_seq, "count": count},
            )
        return {
            "acknowledged_count": count,
            "before_seq": before_seq,
            "ack_scope": "consumer_bulk_decision",
            "chatgpt_chat_delivery": "unverified",
        }
