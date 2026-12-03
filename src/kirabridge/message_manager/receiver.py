"""One bounded worker per recipient; replies use authenticated recipient MCP."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

from kirabridge.bridge_core.models import (
    AgentInput,
    BridgeError,
    UncertainExecution,
    canonical,
    digest,
)
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.message_manager import MessageSend
from kirabridge.team_manager.coordinator_prefix import with_role


def separate_managed_eligible(config, created: float, recipient: str | None = None) -> bool:
    """Check the explicit cutoff or the recipient's explicitly managed team route."""
    cutoff = config.messaging.separate_managed_after
    if cutoff is not None and float(created) >= float(cutoff):
        return True
    worker = config.team.workers.get(recipient) if recipient is not None else None
    return bool(
        worker is not None
        and worker.agent == recipient
        and worker.execution_scope == "separate_managed_session"
        and recipient in config.messaging.receivers
    )


class MessageReceiver:
    WAIT_REASONS = {
        "session_busy",
        "visible_target_busy",
        "visible_target_not_ready",
        "desktop_locked",
        "desktop_session_inactive",
        "visible_target_working",
        "visible_input_not_empty",
        "visible_target_scrolled",
        "visible_target_unknown",
        "session_observation_timeout",
        "session_observation_invalid",
        "visible_absence_unproven",
    }
    # Busy or not ready, and no input was attempted: defer and retry automatically.
    # A wrong window and permission failures stay permanent refusals. Every
    # WAIT_REASONS code belongs here too, so the two sets cannot drift apart again.
    DEFER_UNSENT = WAIT_REASONS | {
        "execution_busy",
        "delivery_timeout",
        "session_observation_timeout",
        "session_observation_invalid",
        "visible_absence_unproven",
    }
    # The pure pre-claim OS-observation class: a read-only probe
    # (native_process_catalog/native_shell_snapshot/native_process_identity in
    # platform_adapters/terminal_app.py -- catalog(), process_identity(), process_ids())
    # that times out, returns an unparseable/invalid inventory, or cannot prove a PID's
    # absence. None of the three ever proves an input attempt. Unlike the other
    # DEFER_UNSENT reasons above (which legitimately wait for an external state change
    # with no deadline of their own), these get a bounded number of backed-off retries
    # instead of an unbounded wait, so a persistently broken probe still surfaces as a
    # final failure rather than hiding forever.
    OBSERVATION_RETRY_CODES = {
        "session_observation_timeout",
        "session_observation_invalid",
        "visible_absence_unproven",
    }
    OBSERVATION_RETRY_WINDOW = 120.0
    # Queues are off: anything older than this is discarded, never delivered late.
    LATE_SECONDS = 30.0

    def __init__(self, bridge):
        self.bridge = bridge
        self.messages = bridge.messages
        self.worker = None
        self.stopping = False
        self.recovered_handoffs = set()
        self.loop = None
        self._stops_in_progress = 0
        from kirabridge.message_manager.direct import DirectDelivery

        self.direct = DirectDelivery(self)

    async def start(self):
        self.loop = asyncio.get_running_loop()
        if self._stops_in_progress:
            return
        if self.direct._stop_task is not None and not self.direct._stop_task.done():
            return  # A cancelled stop observer must not reopen admission during owned cleanup.
        if self.worker and self.worker.done():
            if not self.worker.cancelled():
                self.worker.exception()  # Consume the finished task before replacing its handle.
            self.worker = None
        if self.worker:
            return
        self.recovered_handoffs.clear()
        recovered_native = []
        # The task dispatcher owns the exclusive runtime lock before this is called.
        with self.bridge.store.transaction():
            rows = self.bridge.store.db.execute(
                "SELECT j.*,m.id,m.sender,m.recipient,m.request_reply,m.body FROM message_jobs j "
                "JOIN messages m ON m.id=j.message_id WHERE j.state='running'"
            ).fetchall()
            for row in rows:
                if self._reply_can_finish(row):
                    self.recovered_handoffs.add(row["message_id"])
                    continue  # Return already happened; do not interrupt or paste again.
                if receipt := self.direct.native_reply_receipt(row):
                    recovered_native.append((row, receipt))
                    continue
                previous = json.loads(row["evidence"])
                native = (
                    previous
                    if isinstance(previous, dict)
                    and previous.get("session_scope") == "existing_native_codex_root"
                    else {}
                )
                self._finish(
                    row["message_id"],
                    "unknown",
                    {
                        **native,
                        "reason": "receiver_restart",
                        "last_observation": previous,
                    },
                    "interrupted",
                )
            queued = self.bridge.store.db.execute(
                "SELECT m.id,m.recipient,m.created FROM messages m "
                "JOIN message_jobs j ON j.message_id=m.id WHERE j.state='queued' "
                "AND NOT EXISTS (SELECT 1 FROM queue_holds h "
                "WHERE h.queue_id='messages' AND h.item_id=m.id)"
            ).fetchall()
            cutoff = self.bridge.config.messaging.separate_managed_after
            for row in queued:
                if row["recipient"] not in self.bridge.config.messaging.receivers:
                    # A configured cutoff preserves older jobs instead of
                    # marking them blocked when their receiver is absent.
                    if cutoff is not None and row["created"] < cutoff:
                        continue
                    self._finish(row["id"], "blocked", {"reason": "receiver_removed"})
            # Queues are permanently off: nothing is delivered after the fact.
            for row in self.bridge.store.db.execute(
                "SELECT message_id FROM message_jobs WHERE state='queued'"
            ).fetchall():
                self._discard_unsent(row["message_id"], "queue_disabled")
        self._reconcile_recovered_handoffs()
        for row, receipt in recovered_native:
            self.direct.recover_native_reply(row, receipt)
        if not self.bridge.config.messaging.receivers:
            return
        self.stopping = False
        self.direct.accepting = True
        self.messages.delivery_hook = self._submit_new
        self.worker = asyncio.create_task(self._loop())
        self._admit_pristine_tickets()

    async def stop(self):
        self._stops_in_progress += 1
        self.messages.delivery_hook = None
        self.stopping = True
        self.messages.wake.set()
        worker = self.worker
        try:
            try:
                await self.direct.stop()
            finally:
                if worker:
                    # Never observe a replacement worker from a concurrent start.
                    try:
                        await asyncio.shield(worker)
                    finally:
                        if self.worker is worker and worker.done():
                            self.worker = None
        finally:
            self._stops_in_progress -= 1

    def _admit_pristine_tickets(self):
        """Tickets queued before a restart/drain are new authorizations, not old backlog.

        The loop skips non-deferred queued visible jobs (old inventory). A team ticket that
        never reached input and is younger than queue_stale_seconds is submitted once.
        """
        rows = self.bridge.store.db.execute(
            "SELECT m.id,m.sender,j.evidence FROM messages m "
            "JOIN message_jobs j ON j.message_id=m.id WHERE j.state='queued' "
            "AND m.idem LIKE 'team:%' AND m.acknowledged IS NULL AND m.created>=? "
            "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE "
            "h.queue_id='messages' AND h.item_id=m.id)",
            (time.time() - self.bridge.config.queue_stale_seconds,),
        ).fetchall()
        for row in rows:
            if json.loads(row["evidence"] or "{}"):
                continue  # already observed or waiting: the loop owns it
            try:
                self._submit_new(row["sender"], row["id"])
            except Exception as error:  # noqa: BLE001 - visible, never silent
                with self.bridge.store.transaction():
                    self.bridge.store.audit(
                        "message.ticket_admit_failed",
                        row["sender"],
                        None,
                        {
                            "message_id": row["id"],
                            "error": f"{type(error).__name__}: {error}"[:300],
                        },
                    )

    def _submit_new(self, principal, message_id):
        row = self.bridge.store.db.execute(
            "SELECT created,recipient FROM messages WHERE id=?", (message_id,)
        ).fetchone()
        if self.bridge.config.visible_handoffs.enabled and not separate_managed_eligible(
            self.bridge.config, row["created"], row["recipient"]
        ):
            self.direct.submit(principal, message_id)
            return
        # Queues are off: a recipient that still runs another job is not ready.
        busy = self.bridge.store.db.execute(
            "SELECT 1 FROM message_jobs j JOIN messages m ON m.id=j.message_id "
            "WHERE j.state='running' AND m.recipient=? AND j.message_id<>?",
            (row["recipient"], message_id),
        ).fetchone()
        if busy:
            self._discard_unsent(message_id, "execution_busy")

    def submit_threadsafe(self, principal, message_id):
        """Admit one new internal ticket from sync or async callers; no-op while stopped."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            if self.loop is not None and not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self._submit_new, principal, message_id)
            return
        self._submit_new(principal, message_id)

    async def send(self, principal, message, *, completion_target=None):
        """Observe one new visible admission, never resubmit a recorded ID."""
        recorded = self.bridge.store.db.execute(
            "SELECT id FROM messages WHERE sender=? AND idem=?",
            (principal, message.idempotency_key),
        ).fetchone()
        result = self.messages.send(principal, message, completion_target=completion_target)
        if "id" not in result or result.get("message_buffer"):
            return result
        identifier = result["id"]
        job = result.get("processing")
        message_row = self.bridge.store.db.execute(
            "SELECT recipient FROM messages WHERE id=?", (identifier,)
        ).fetchone()
        visible = self.bridge.config.visible_handoffs.enabled and not separate_managed_eligible(
            self.bridge.config, result["created"], message_row["recipient"]
        )
        if not job or not visible:
            return result
        if not recorded and job["state"] == "queued" and not self.direct.accepting:
            self.direct.fail(
                identifier, BridgeError("receiver_unavailable", "Direct receiver is not running")
            )
        if identifier in self.direct.active:
            await self.direct.wait_delivery(identifier)
        result = self.messages.get(principal, identifier)
        job = result["processing"]
        if job["state"] == "queued" and job["evidence"].get("waiting_for_visible_target") is True:
            return result
        if job["state"] == "queued":
            # No active runtime attempt means a historical/unadmitted record.
            # Its ID remains readable, but reading it never starts delivery.
            result["delivery"] = {
                "status": "not_admitted",
                "automatic_retry": False,
                "next_step": "Inspect the original record; do not resend or release history",
            }
            result["error"] = {
                "code": "delivery_not_admitted",
                "message": "No active delivery attempt for this record; inspect without replay",
            }
        elif job["state"] in {"failed", "blocked", "cancelled", "unknown"}:
            delivery_confirmed = job["evidence"].get("completion_scope") in {
                "visible_input_delivery",
                "native_input_delivery",
            }
            result["error"] = {
                "code": job["error"] or job["evidence"].get("reason", "delivery_not_admitted"),
                "message": (
                    "Input submitted but reply unconfirmed; inspect this message ID, never replay"
                    if delivery_confirmed
                    else "Message delivery unconfirmed; inspect this message ID, never replay"
                ),
            }
        return result

    def _reply_can_finish(self, row):
        """A delivered visible handoff is waiting for its reply, not for another paste."""
        try:
            evidence = json.loads(row["evidence"] or "{}")
        except (TypeError, ValueError):
            return False
        handoff_id = evidence.get("handoff_id") if isinstance(evidence, dict) else None
        if not handoff_id or handoff_id != row["run_id"]:
            return False
        handoff = self.bridge.store.db.execute(
            "SELECT h.state FROM visible_handoffs h JOIN messages m ON m.id=h.message_id "
            "WHERE h.id=? AND m.id=? AND h.principal=m.sender AND h.target=m.recipient",
            (handoff_id, row["message_id"]),
        ).fetchone()
        return bool(handoff) and handoff["state"] in {
            "return_sent",
            "sent",
            "confirmed",
            "completed",
        }

    def _local_reply_evidence(self, message_id, run_id, result, *, recovered=False):
        """Observed local protocol results never impersonate an authenticated peer."""
        from kirabridge.bridge_core.config import VisibleTerminalBinding
        from kirabridge.platform_adapters.codex_reply import MAX_ANSWER_BYTES, MAX_LOG_BYTES

        try:
            proof = result.get("evidence") if isinstance(result, dict) else None
            if (
                not isinstance(result, dict)
                or result.get("success") is not True
                or result.get("scope") != "local_agent_turn"
                or result.get("reply_source") != "bound_local_codex_rollout"
                or result.get("agent_confirmed") is not False
                or result.get("request_reply_satisfied") is not True
                or result.get("work_completion_verified") is not False
                or result.get("project_completion_verified") is not False
                or result.get("reply_id") is not None
                or not isinstance(result.get("text"), str)
                or not result["text"].strip()
                or len(result["text"].encode("utf-8")) > MAX_ANSWER_BYTES
                or not isinstance(proof, dict)
                or proof.get("message_id") != message_id
                or proof.get("handoff_id") != run_id
                or proof.get("reply_id") is not None
                or proof.get("reply_source") != "bound_local_codex_rollout"
                or proof.get("completion_scope") != "local_agent_turn"
                or proof.get("identity_scope")
                != "OS_process_and_local_protocol_not_authenticated_mailbox"
                or proof.get("agent_confirmed") is not False
                or proof.get("request_reply_satisfied") is not True
                or proof.get("process_writer_verified") is not True
                or proof.get("task_complete_observed") is not True
                or type(proof.get("baseline_offset")) is not int
                or not 0 < proof["baseline_offset"] <= MAX_LOG_BYTES
                or any(
                    not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,256}", value)
                    for value in (
                        proof.get(key) for key in ("turn_id", "user_item_id", "final_item_id")
                    )
                )
                or proof["user_item_id"] == proof["final_item_id"]
                or any(
                    not isinstance(proof.get(key), str)
                    or not re.fullmatch(r"[a-f0-9]{64}", proof[key])
                    for key in ("baseline_sha256", "appended_sha256", "expected_payload_sha256")
                )
                or any(
                    key.startswith("authenticated_")
                    for value in (result, proof, proof.get("protocol_binding"))
                    if isinstance(value, dict)
                    for key in value
                )
                or not isinstance(proof.get("binding"), dict)
                or not isinstance(proof.get("protocol_binding"), dict)
            ):
                raise ValueError("invalid_local_reply_result")
            binding = VisibleTerminalBinding.model_validate(proof["binding"])
            protocol = proof["protocol_binding"]
            thread, path, cwd = (protocol.get(key) for key in ("thread_id", "rollout_path", "cwd"))
            if (
                not isinstance(thread, str)
                or not re.fullmatch(r"[a-f0-9-]{36}", thread)
                or not isinstance(path, str)
                or len(path) > 4096
                or not Path(path).is_absolute()
                or ".." in Path(path).parts
                or Path(path).suffix != ".jsonl"
                or any(ord(char) < 32 for char in path)
                or binding.expected_pid == binding.agent_pid
                or (
                    cwd is not None
                    and (
                        not isinstance(cwd, str)
                        or len(cwd) > 4096
                        or not Path(cwd).is_absolute()
                        or ".." in Path(cwd).parts
                        or any(ord(char) < 32 for char in cwd)
                    )
                )
                or (
                    binding.codex_thread_id is not None
                    and (
                        protocol.get("origin") != "explicit_verified_writer"
                        or binding.codex_thread_id != thread
                        or binding.codex_rollout_path != path
                    )
                )
                or (
                    binding.codex_thread_id is None
                    and (protocol.get("origin") != "process_writer_discovery" or cwd is None)
                )
            ):
                raise ValueError("invalid_local_protocol_binding")
            original = self.bridge.store.db.execute(
                "SELECT body,sender,recipient FROM messages WHERE id=?", (message_id,)
            ).fetchone()
            if (
                original is None
                or original["recipient"] != "codex"
                or proof["expected_payload_sha256"]
                != hashlib.sha256(original["body"].encode("utf-8")).hexdigest()
            ):
                raise ValueError("original_body_mismatch")
            handoff = self.bridge.store.db.execute(
                "SELECT binding,state,message_id,principal,target FROM visible_handoffs WHERE id=?",
                (run_id,),
            ).fetchone()
            if handoff and (
                handoff["state"] != "completed"
                or handoff["message_id"] != message_id
                or handoff["principal"] != original["sender"]
                or handoff["target"] != original["recipient"]
                or json.loads(handoff["binding"]) != proof["binding"]
            ):
                raise ValueError("original_handoff_binding_mismatch")
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            raise BridgeError(
                "local_reply_conflict", "Bound local reply evidence does not match this message"
            ) from None
        return {
            **proof,
            "run_id": run_id,
            "session_scope": "existing_visible_terminal",
            "completion_scope": "local_agent_turn",
            "reply_source": "bound_local_codex_rollout",
            "agent_confirmed": False,
            "agent_turn_completed": True,
            "agent_work_completion_verified": False,
            "project_completion_verified": False,
            "request_reply_satisfied": True,
            "response_sha256": digest(result["text"]),
            "response_preview": result["text"][:320],
            "response_truncated": False,
            "local_reply_result": result,
            "reconciled_without_input": recovered,
            "automatic_retry": False,
        }

    def _existing_reply(self, message_id):
        original = self.bridge.store.db.execute(
            "SELECT sender, recipient, acknowledged FROM messages WHERE id=?", (message_id,)
        ).fetchone()
        if original is None or original["acknowledged"] is None:
            return None
        reply = self.bridge.store.db.execute(
            "SELECT id FROM messages WHERE reply_to=? AND sender=? AND recipient=? "
            "AND kind IN ('result','answer') ORDER BY seq LIMIT 1",
            (message_id, original["recipient"], original["sender"]),
        ).fetchone()
        return reply["id"] if reply else None

    def _reconcile_recovered_handoffs(self, recipient=None):
        """Observe only waiters lost at startup; never touch a new running turn or send input."""
        for message_id in tuple(self.recovered_handoffs):
            with self.bridge.store.transaction():
                row = self.bridge.store.db.execute(
                    "SELECT j.message_id,j.state,j.evidence,j.run_id,m.sender,m.recipient "
                    "FROM message_jobs j JOIN messages m ON m.id=j.message_id "
                    "WHERE j.message_id=?",
                    (message_id,),
                ).fetchone()
                if row is not None and recipient is not None and row["recipient"] != recipient:
                    continue
                if row is None or row["state"] != "running" or not self._reply_can_finish(row):
                    self.recovered_handoffs.discard(message_id)
                    continue  # In particular, never reconcile an unknown or blocked history.
                local_handoff = self.bridge.store.db.execute(
                    "SELECT state,evidence FROM visible_handoffs WHERE id=? AND message_id=? "
                    "AND principal=? AND target=?",
                    (row["run_id"], message_id, row["sender"], row["recipient"]),
                ).fetchone()
                reply_id = self._existing_reply(message_id)
                if local_handoff and local_handoff["state"] == "completed":
                    if reply_id:
                        # A genuine authenticated return does not depend on the
                        # shape of an optional local cache. This handoff is already
                        # terminal; retain the existing principal read check.
                        try:
                            self.bridge.visible_handoffs._recovery_task_read(
                                row["run_id"], row["sender"], row["recipient"], message_id
                            )
                        except BridgeError as exc:
                            if exc.code != "forbidden":
                                raise
                            continue
                        evidence = json.loads(row["evidence"])
                        evidence.pop("local_reply_result", None)
                        if evidence.get("completion_scope") == "local_agent_turn":
                            evidence.pop("response_preview", None)
                            evidence.pop("response_sha256", None)
                        self._finish(
                            message_id,
                            "completed",
                            {
                                **evidence,
                                "completion_scope": "agent_turn",
                                "reply_source": "authenticated_bridge_mailbox",
                                "agent_confirmed": True,
                                "request_reply_satisfied": True,
                                "reason": "reply_already_recorded",
                                "reconciled_without_input": True,
                                "automatic_retry": False,
                            },
                            reply_id=reply_id,
                        )
                        self.recovered_handoffs.discard(message_id)
                        continue
                    try:
                        saved = json.loads(local_handoff["evidence"])
                        if not isinstance(saved, dict):
                            raise ValueError("invalid_local_handoff_evidence")
                        has_local = (
                            "local_reply_result" in saved
                            or saved.get("completion_scope") == "local_agent_turn"
                        )
                        if has_local:
                            local = self._local_reply_evidence(
                                message_id,
                                row["run_id"],
                                saved.get("local_reply_result"),
                                recovered=True,
                            )
                    except (ValueError, TypeError, AttributeError, RecursionError, BridgeError):
                        self._finish(
                            message_id,
                            "unknown",
                            {"reason": "local_reply_conflict", "automatic_retry": False},
                            "local_reply_conflict",
                        )
                        self.recovered_handoffs.discard(message_id)
                        continue
                    if has_local:
                        self._finish(message_id, "completed", local)
                        self.recovered_handoffs.discard(message_id)
                        continue
                if not reply_id or local_handoff is None:
                    continue
                evidence = json.loads(row["evidence"])
                try:
                    self.bridge.visible_handoffs._recovery_task_read(
                        row["run_id"], row["sender"], row["recipient"], message_id
                    )
                    self.bridge.security.principal(row["sender"], "message.read")
                except BridgeError as exc:
                    if exc.code != "forbidden":
                        raise
                    continue  # Revoked historical access must not stop other receiver work.
                handoff = self.bridge.visible_handoffs._reconcile_owned(
                    row["run_id"], row["sender"], row["recipient"], message_id
                )
                if handoff["state"] != "completed":
                    continue
                self._finish(
                    message_id,
                    "completed",
                    {
                        **evidence,
                        "reason": "reply_already_recorded",
                        "reconciled_without_input": True,
                        "automatic_retry": False,
                    },
                    reply_id=reply_id,
                )
            self.recovered_handoffs.discard(message_id)

    def reconcile_completed_handoff(self, principal, handoff_id):
        """Explicit late-receipt correction; never restart an UNKNOWN receiver.

        The existing visible_handoff_status call owns this reconciliation. An
        authenticated reply alone is insufficient: the exact persisted run must
        already have an independently completed handoff for this original message.
        """
        self.bridge.security.principal(principal, "task.read")
        self.bridge.security.principal(principal, "message.read")
        with self.bridge.store.transaction():
            handoff = self.bridge.store.db.execute(
                "SELECT * FROM visible_handoffs WHERE id=? AND (principal=? OR target=?)",
                (handoff_id, principal, principal),
            ).fetchone()
            if handoff is None:
                raise BridgeError("not_found", "Visible handoff not found")
            message = self.messages._row(principal, handoff["message_id"])
            job = self.bridge.store.db.execute(
                "SELECT * FROM message_jobs WHERE message_id=?", (message["id"],)
            ).fetchone()
            unchanged = {"reconciled": False, "message_id": message["id"]}
            if job is None or job["state"] != "unknown":
                return {**unchanged, "state": job["state"] if job else None}
            if (
                handoff["state"] != "completed"
                or job["run_id"] != handoff_id
                or handoff["principal"] != message["sender"]
                or handoff["target"] != message["recipient"]
            ):
                return {**unchanged, "state": "unknown", "reason": "completion_unproven"}
            reply = self.bridge.store.db.execute(
                "SELECT id,body FROM messages WHERE reply_to=? AND sender=? AND recipient=? "
                "AND conversation_id=? AND kind IN ('answer','result') ORDER BY seq LIMIT 1",
                (
                    message["id"],
                    message["recipient"],
                    message["sender"],
                    message["conversation_id"],
                ),
            ).fetchone()
            try:
                previous = json.loads(job["evidence"])
            except (ValueError, TypeError, RecursionError):
                return {**unchanged, "state": "unknown", "reason": "invalid_prior_evidence"}
            if not isinstance(previous, dict):
                return {**unchanged, "state": "unknown", "reason": "invalid_prior_evidence"}

            # Preserve the authenticated mailbox route whenever its ACK and
            # exact reply are present. Otherwise accept only a persisted local
            # Codex result that passes the same strict validator used at finish.
            if message["acknowledged"] is None or reply is None:
                try:
                    handoff_evidence = json.loads(handoff["evidence"])
                    local_result = (
                        handoff_evidence.get("local_reply_result")
                        if isinstance(handoff_evidence, dict)
                        else None
                    )
                    if local_result is None or not message["request_reply"]:
                        return {**unchanged, "state": "unknown", "reason": "completion_unproven"}
                    local = self._local_reply_evidence(
                        message["id"], handoff_id, local_result, recovered=True
                    )
                except (ValueError, TypeError, AttributeError, RecursionError):
                    return {**unchanged, "state": "unknown", "reason": "local_reply_conflict"}
                except BridgeError as exc:
                    if exc.code != "local_reply_conflict":
                        raise
                    return {**unchanged, "state": "unknown", "reason": "local_reply_conflict"}

                notice = self.bridge.store.db.execute(
                    "SELECT id FROM completion_notices WHERE source='message' AND source_id=? "
                    "ORDER BY seq DESC LIMIT 1",
                    (message["id"],),
                ).fetchone()
                evidence = {
                    **local,
                    "reason": "completed_local_handoff_reconciled",
                    "handoff_id": handoff_id,
                    "run_id": job["run_id"],
                    "completion_scope": "local_agent_turn",
                    "reply_source": "bound_local_codex_rollout",
                    "agent_confirmed": False,
                    "request_reply_satisfied": True,
                    "project_completion_verified": False,
                    "reconciled_without_input": True,
                    "automatic_retry": False,
                    "previous_state": "unknown",
                    "previous_error": job["error"],
                    "previous_finished": job["finished"],
                    "previous_evidence": previous,
                    "supersedes_notice_id": notice["id"] if notice else None,
                }
                self._record_finish(job, "completed", evidence)
                return {
                    "reconciled": True,
                    "message_id": message["id"],
                    "state": "completed",
                    "reply_source": "bound_local_codex_rollout",
                    "reconciled_without_input": True,
                }

            notice = self.bridge.store.db.execute(
                "SELECT id FROM completion_notices WHERE source='message' AND source_id=? "
                "ORDER BY seq DESC LIMIT 1",
                (message["id"],),
            ).fetchone()
            evidence = {
                "reason": "completed_handoff_reply_reconciled",
                "handoff_id": handoff_id,
                "run_id": job["run_id"],
                "completion_scope": "agent_turn",
                "reply_source": "authenticated_bridge_mailbox",
                "agent_confirmed": True,
                "request_reply_satisfied": True,
                "project_completion_verified": False,
                "reconciled_without_input": True,
                "automatic_retry": False,
                "response_sha256": digest(reply["body"]),
                "response_preview": reply["body"][:320],
                "previous_state": "unknown",
                "previous_error": job["error"],
                "previous_finished": job["finished"],
                "previous_evidence": previous,
                "supersedes_notice_id": notice["id"] if notice else None,
            }
            self._record_finish(job, "completed", evidence, reply_id=reply["id"])
            return {
                "reconciled": True,
                "message_id": message["id"],
                "state": "completed",
                "reply_id": reply["id"],
                "reconciled_without_input": True,
            }

    def _finish(self, message_id, state, evidence, error=None, reply_id=None):

        job = self.bridge.store.db.execute(
            "SELECT * FROM message_jobs WHERE message_id=?", (message_id,)
        ).fetchone()
        if job["state"] not in {"queued", "running"}:
            return  # same job must not create a second completion
        self._record_finish(job, state, evidence, error=error, reply_id=reply_id)

    def _record_finish(self, job, state, evidence, error=None, reply_id=None):
        """Caller has validated the exact prior state and owns the transaction."""
        from kirabridge.completion_manager import completion_payload, record_notice

        message_id = job["message_id"]
        now = time.time()
        row = self.bridge.store.db.execute(
            "SELECT * FROM messages WHERE id=?", (message_id,)
        ).fetchone()
        delivery_scope = evidence.get("completion_scope")
        delivery_only = delivery_scope in {"visible_input_delivery", "native_input_delivery"}
        if state == "completed" and row["request_reply"] and delivery_only:
            state, error = "unknown", "message_reply_unverified"
        self.bridge.store.db.execute(
            "UPDATE message_jobs SET state=?,finished=?,evidence=?,error=?,reply_id=? "
            "WHERE message_id=?",
            (state, now, canonical(evidence), error, reply_id, message_id),
        )
        self.messages._event(
            message_id,
            "message.processing_" + state,
            row["recipient"],
            {"evidence_sha256": digest(evidence), "error": error},
        )
        seq = self.bridge.store.db.execute(
            "SELECT max(seq) FROM message_events WHERE message_id=?", (message_id,)
        ).fetchone()[0]
        task = {
            "id": row["task_id"] or job["run_id"] or "message-" + message_id,
            "message_id": message_id,
            "operation": "message.agent_turn",
            "agent": row["recipient"],
            "state": state,
            "evidence": evidence,
            "error": {"code": error} if error else None,
            "updated": now,
            "finished": now,
            "result": {"text": evidence.get("response_preview", "")},
        }
        if delivery_only:
            task["operation"] = "message." + delivery_scope
            task["result"] = {
                "submitted": True,
                "agent_confirmed": False,
                "agent_work_completion_verified": False,
                "request_reply_satisfied": False,
                "scope": delivery_scope,
            }
        local_reply = evidence.get("completion_scope") == "local_agent_turn"
        if local_reply:
            task["operation"] = "message.local_agent_turn"
            task["result"] = evidence["local_reply_result"]
        payload = completion_payload(task, seq, source="message")
        payload.update(
            message_id=message_id,
            run_id=job["run_id"],
            conversation_id=row["conversation_id"],
            reply_id=reply_id,
        )
        if job["state"] == "unknown" and evidence.get("supersedes_notice_id"):
            # Only explicit proven reconciliation can reach this writer from
            # UNKNOWN. Existing notices stay immutable, including their receipts.
            payload["supersedes"] = evidence["supersedes_notice_id"]
        if delivery_only:
            payload.update(
                completion_scope=delivery_scope,
                agent_confirmed=False,
                agent_work_completion_verified=False,
                request_reply_satisfied=False,
                summary="Message text submitted; agent acknowledgement and reply unconfirmed",
            )
        if evidence.get("externally_acknowledged"):
            payload["outcome"] = "not_executed"
            payload["summary"] = "Message acknowledged externally; no receiver turn executed"
        route = self.bridge.store.db.execute(
            "SELECT target FROM message_completion_routes WHERE message_id=?", (message_id,)
        ).fetchone()
        record_notice(
            self.bridge.store,
            row["sender"],
            route[0] if route else "default",
            "message",
            message_id,
            seq,
            payload,
        )
        self._report_team_delivery(row, state, error)

    def _report_team_delivery(self, row, state, error):
        """Write the ticket outcome back into the team log; never an acknowledgement."""
        from kirabridge.team_manager import TICKET_PREFIX

        idem = row["idem"] or ""
        if not idem.startswith(TICKET_PREFIX):
            return
        team_message_id = idem[len(TICKET_PREFIX) :]
        team = self.bridge.store.db.execute(
            "SELECT team_id FROM team_messages WHERE id=?", (team_message_id,)
        ).fetchone()
        if team is None:
            return
        ok = state == "completed"
        self.bridge.teams._event(
            team["team_id"],
            row["sender"],
            "team.message_delivered" if ok else "team.message_delivery_failed",
            team_message_id,
            recipient=row["recipient"],
            ticket=row["id"],
            state=state,
            **({"error_code": error} if error else {}),
        )

    def _claim(self, message_id, *, direct=False, interim=False, native=False):
        config = self.bridge.config.messaging
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT m.*,j.evidence AS job_evidence "
                "FROM messages m JOIN message_jobs j ON j.message_id=m.id "
                "WHERE m.id=? AND j.state='queued' "
                "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE "
                "h.queue_id='messages' AND h.item_id=m.id)",
                (message_id,),
            ).fetchone()
            if not row:
                return None
            row = dict(row)
            previous = json.loads(row.pop("job_evidence"))
            if not self.bridge.store.can_claim(row["created"]):
                return None
            if row["acknowledged"]:
                self._finish(message_id, "completed", {"externally_acknowledged": True})
                return None

            def blocked(reason):
                evidence = {"reason": reason}
                if direct:
                    evidence.update(
                        phase="direct_admission",
                        terminal_input_attempted=False,
                        automatic_retry=False,
                    )
                self._finish(message_id, "blocked", evidence)
                if direct:
                    # Only this fresh direct attempt was refused before claim.
                    # Its body must not be delivered later by an inbox poll.
                    self.bridge.queues._place_hold(
                        row["sender"], "messages", message_id, "direct_admission_rejected"
                    )
                    self.bridge.store.audit(
                        "queue.admission_rejected",
                        row["sender"],
                        None,
                        {
                            "queue": "messages",
                            "item_id": message_id,
                            "reason": reason,
                            "terminal_input_attempted": False,
                            "history_preserved": True,
                        },
                    )

            if row[
                "created"
            ] <= time.time() - self.bridge.config.queue_stale_seconds and self._delivery_evidenced(
                message_id, row
            ):
                # Age alone does not block a message that was never sent.
                blocked("stale_queue_expired")
                return None
            # Both run ceilings are rolling one-hour counters. They are displayed
            # when crossed and never reject, block, or hold the message.
            # They are not identity, authentication or dedupe guards: those are
            # enforced before this point and must never depend on these counters.
            # Exempt only the exact run claimed by DirectDelivery for steering.
            # A queued interim target can instead reach agents.execute through
            # the managed cutoff route, so the original message is not proof.
            delivery_only_claim = (
                "AND NOT EXISTS (SELECT 1 FROM message_events e WHERE e.message_id=m.id "
                "AND e.kind='message.processing_claimed' "
                "AND json_extract(e.evidence,'$.run_id')=j.run_id "
                "AND json_type(e.evidence,'$.interim_delivery')='true')"
            )
            since = time.time() - 3600
            conversation_runs = self.bridge.store.db.execute(
                "SELECT count(*) FROM message_jobs j JOIN messages m ON m.id=j.message_id "
                "WHERE m.conversation_id=? AND j.claimed>? " + delivery_only_claim,
                (row["conversation_id"], since),
            ).fetchone()[0]
            hourly_runs = self.bridge.store.db.execute(
                "SELECT count(*) FROM message_jobs j JOIN messages m ON m.id=j.message_id "
                "WHERE m.recipient=? AND j.claimed>? " + delivery_only_claim,
                (row["recipient"], since),
            ).fetchone()[0]
            limit_notes = []
            if not interim and conversation_runs >= config.max_runs_per_conversation:
                limit_notes.append("conversation_run_limit")
            if not interim and hourly_runs >= config.max_runs_per_hour:
                limit_notes.append("hourly_run_limit")
            noted = {}
            if limit_notes:
                noted = {
                    "limit_notes": limit_notes,
                    "conversation_runs": conversation_runs,
                    "hourly_runs": hourly_runs,
                }
            run_id = "channel-" + uuid.uuid4().hex
            scope = (
                "existing_native_codex_root"
                if native
                else "separate_managed_session"
                if separate_managed_eligible(self.bridge.config, row["created"], row["recipient"])
                else "existing_visible_terminal"
                if self.bridge.config.visible_handoffs.enabled
                else "separate_managed_session"
            )
            claim_evidence = {"session_scope": scope, **noted}
            if "observation_retry" in previous:
                claim_evidence["observation_retry"] = previous["observation_retry"]
            self.bridge.store.db.execute(
                "UPDATE message_jobs SET state='running',run_id=?,claimed=?,evidence=?,"
                "execution_cwd=? "
                "WHERE message_id=?",
                (
                    run_id,
                    time.time(),
                    canonical(claim_evidence),
                    config.receivers[row["recipient"]].cwd,
                    message_id,
                ),
            )
            self.messages._event(
                message_id,
                "message.processing_claimed",
                row["recipient"],
                {
                    "run_id": run_id,
                    "session_scope": scope,
                    **noted,
                    **({"interim_delivery": True} if direct and interim else {}),
                },
            )
            return row, run_id

    def _delivery_evidenced(self, message_id, row):
        """True when a paste, receipt, or uncertain attempt is already recorded."""
        if any(row[key] is not None for key in ("delivered", "acknowledged")) or (
            row["receipt"] is not None and not str(row["idem"]).startswith("team:")
        ):
            return True
        job = self.bridge.store.db.execute(
            "SELECT started, evidence FROM message_jobs WHERE message_id=?",
            (message_id,),
        ).fetchone()
        if job is None or job["started"] is not None:
            return True
        try:
            evidence = json.loads(job["evidence"] or "{}")
        except (ValueError, TypeError):
            return True
        if not isinstance(evidence, dict):
            return True
        if evidence.get("terminal_input_attempted", False) is not False:
            return True
        handoffs = self.bridge.store.db.execute(
            "SELECT state, evidence FROM visible_handoffs WHERE message_id=?",
            (message_id,),
        ).fetchall()
        for handoff in handoffs:
            try:
                saved = json.loads(handoff["evidence"] or "{}")
            except (ValueError, TypeError):
                return True
            safe_abort = (
                handoff["state"] == "interrupted"
                and isinstance(saved, dict)
                and saved.get("preinput_abort") is True
                and saved.get("terminal_input_attempted") is False
            )
            if not safe_abort:
                return True
        return False

    def _deferred_unsent(self, row):
        """True only for a queued message that never attempted input."""
        try:
            evidence = json.loads(row["evidence"] or "{}")
        except (ValueError, TypeError):
            return False
        return (
            isinstance(evidence, dict)
            and evidence.get("waiting_for_visible_target") is True
            and evidence.get("terminal_input_attempted") is False
            and evidence.get("reason") in self.DEFER_UNSENT
        )

    def _recipient_turn_open(self, recipient):
        """Do not paste into a pane that an in-flight turn still holds.

        A finished dispatcher call may leave its own job running. That row does
        not by itself block a later delivery. The shared pane does: another
        recipient's running turn, or this admission's pane key, must end first.
        """
        if ("recipient", recipient) in self.direct.targets:
            return True
        if not self.bridge.config.visible_handoffs.enabled:
            return False
        binding = self.bridge.config.visible_handoffs.bindings.get(recipient)
        if binding is None:
            return False
        if ("pane", binding.pane_id) in self.direct.targets:
            return True
        others = [
            name
            for name, other in self.bridge.config.visible_handoffs.bindings.items()
            if name != recipient and other.pane_id == binding.pane_id
        ]
        if not others:
            return False
        marks = ",".join("?" for _ in others)
        return bool(
            self.bridge.store.db.execute(
                "SELECT 1 FROM message_jobs j JOIN messages m ON m.id=j.message_id "
                f"WHERE j.state='running' AND m.recipient IN ({marks}) LIMIT 1",
                tuple(others),
            ).fetchone()
        )

    def _observation_retry_expired(self, message_id, reason, observation, retry):
        """Bounded-retry deadline reached: finalize instead of waiting forever.

        Mirrors the direct-admission failure in DirectDelivery._settle (hold placed,
        job finished as failed) so a persistently broken observation surfaces the
        same way the original unbounded-wait case would have, once its budget runs out.
        """
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT state FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            if not row or row["state"] != "queued":
                return
            message_row = self.bridge.store.db.execute(
                "SELECT sender FROM messages WHERE id=?", (message_id,)
            ).fetchone()
            evidence = {
                "reason": reason,
                "phase": "direct_admission",
                "terminal_input_attempted": False,
                "automatic_retry": False,
                "observation_retry": retry,
            }
            if observation is not None:
                evidence["observation"] = observation
            if not self.bridge.store.db.execute(
                "SELECT 1 FROM queue_holds WHERE queue_id='messages' AND item_id=?",
                (message_id,),
            ).fetchone():
                self.bridge.queues._place_hold(
                    message_row["sender"], "messages", message_id, "direct_admission_rejected"
                )
                self.bridge.store.audit(
                    "queue.admission_rejected",
                    message_row["sender"],
                    None,
                    {
                        "queue": "messages",
                        "item_id": message_id,
                        "source": "direct_admission_rejected",
                        "terminal_input_attempted": False,
                        "history_preserved": True,
                    },
                )
            self._finish(message_id, "failed", evidence, reason)

    def _discard_unsent(self, message_id, reason, observation=None):
        """Deliver immediately or discard: no queue, no later delivery, no automatic retry."""
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT state FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            if not row or row["state"] != "queued":
                return
            evidence = {
                "reason": reason,
                "phase": "queue_disabled",
                "terminal_input_attempted": False,
                "automatic_retry": False,
                "discarded": True,
            }
            if observation is not None:
                evidence["observation"] = observation
            self._finish(message_id, "failed", evidence, reason)

    def _waiting(self, message_id, reason, observation=None):
        """Queues are off: a not-ready target discards the message instead of waiting."""
        self._discard_unsent(message_id, reason, observation)

    def _waiting_legacy_unused(self, message_id, reason, observation=None):
        """A pre-dispatch observation is not a failed turn or an input attempt.

        Most reasons here wait for an external state change with no deadline of
        their own (a busy session, a locked Mac): the state will eventually move.
        A reason in OBSERVATION_RETRY_CODES is different -- a technical read-only
        probe failure with no proof it will ever clear -- so it gets the same
        no-input deferral but bounded: a capped exponential backoff and a fixed
        retry deadline (OBSERVATION_RETRY_WINDOW), after which it is finished as
        a final failure instead of waiting forever.
        """
        now = time.time()
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT state,evidence FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            previous = json.loads(row["evidence"]) if row else {}
            retry = None
            if reason in self.OBSERVATION_RETRY_CODES:
                saved = previous.get("observation_retry") or {}
                first = saved.get("first_failure_at", now)
                attempts = saved.get("attempts", 0) + 1
                deadline = saved.get("deadline", first + self.OBSERVATION_RETRY_WINDOW)
                if now >= deadline:
                    retry = {
                        "first_failure_at": first,
                        "attempts": attempts,
                        "deadline": deadline,
                    }
                    self._observation_retry_expired(message_id, reason, observation, retry)
                    return
                retry = {
                    "first_failure_at": first,
                    "attempts": attempts,
                    "deadline": deadline,
                    "next_attempt_at": min(deadline, now + min(30, 2 ** min(attempts, 5))),
                }
            evidence = {
                "session_scope": "existing_visible_terminal",
                "waiting_for_visible_target": True,
                "reason": reason,
                "terminal_input_attempted": False,
                "waiting_message": {
                    "session_busy": "Die Sitzung ist belegt; die Nachricht wartet ohne Eingabe.",
                    "visible_target_busy": "Eine frühere Übergabe muss noch abgeglichen werden.",
                    "visible_target_not_ready": (
                        "Das Agentenfenster ist noch nicht eingabebereit."
                    ),
                    "desktop_locked": "Mac gesperrt; die Nachricht wartet ohne Eingabe.",
                    "desktop_session_inactive": "Die Mac-Sitzung ist nicht am Bildschirm aktiv.",
                    "visible_target_working": "Der angebundene Agent arbeitet; Nachricht wartet.",
                    "visible_input_not_empty": (
                        "Vorhandener Eingabetext wird nicht überschrieben."
                    ),
                    "visible_target_scrolled": "Zur aktuellen Eingabeansicht zurückkehren.",
                    "visible_target_unknown": "Bereitschaft nicht eindeutig; Diagnose ansehen.",
                    "execution_busy": "Ein früherer Lauf ist noch offen; die Nachricht wartet.",
                    "delivery_timeout": (
                        "Die Zustellung wartete ohne Eingabe und wird erneut geprüft."
                    ),
                    "session_observation_timeout": (
                        "Die reine Beobachtung war zu langsam; "
                        "wird ohne Eingabe befristet erneut versucht."
                    ),
                    "session_observation_invalid": (
                        "Die reine Prozessbeobachtung war unvollständig; "
                        "wird ohne Eingabe befristet erneut versucht."
                    ),
                    "visible_absence_unproven": (
                        "Die reine Abwesenheitsprüfung war nicht belastbar; "
                        "wird ohne Eingabe befristet erneut versucht."
                    ),
                }[reason],
            }
            if retry is not None:
                evidence["observation_retry"] = retry
            if observation is not None:
                evidence["observation"] = observation
            if "receiver_retry" in previous:
                evidence["receiver_retry"] = previous["receiver_retry"]

            def comparable(value):
                value = {**value}
                if "observation" in value:
                    value["observation"] = {**value["observation"]}
                    value["observation"].pop("observed_at", None)
                return value

            if row and row["state"] == "queued" and previous != evidence:
                self.bridge.store.db.execute(
                    "UPDATE message_jobs SET evidence=? WHERE message_id=?",
                    (canonical(evidence), message_id),
                )
                if comparable(previous) != comparable(evidence):
                    self.messages._event(
                        message_id, "message.waiting_for_visible_target", "local", evidence
                    )

    def _queue_unsent(self, message_id, reason, run_id, state, *, observation=None):
        """Only without input or with a recorded preinput abort; never replay uncertainty."""
        return False  # Queues are off: a failed or unsent message is never requeued.
        if reason not in self.WAIT_REASONS or state not in {"running", "failed"}:
            return False
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT j.*,m.acknowledged FROM message_jobs j JOIN messages m "
                "ON m.id=j.message_id WHERE j.message_id=?",
                (message_id,),
            ).fetchone()
            handoffs = self.bridge.store.db.execute(
                "SELECT state,evidence FROM visible_handoffs WHERE id=? OR message_id=?",
                (run_id, message_id),
            ).fetchall()
            if (
                not row
                or row["state"] != state
                or row["run_id"] != run_id
                or row["started"] is not None
                or row["acknowledged"] is not None
                or state == "failed"
                and row["error"] != reason
                or any(
                    h["state"] != "interrupted"
                    or json.loads(h["evidence"]).get("preinput_abort") is not True
                    or json.loads(h["evidence"]).get("terminal_input_attempted") is not False
                    for h in handoffs
                )
            ):
                return False
            self.bridge.store.db.execute(
                "UPDATE message_jobs SET state='queued',run_id=NULL,claimed=NULL,started=NULL,"
                "finished=NULL,error=NULL,reply_id=NULL,execution_cwd=NULL WHERE message_id=?",
                (message_id,),
            )
            evidence = {
                "previous_run_id": run_id,
                "previous_state": state,
                "reason": reason,
                "terminal_input_attempted": False,
            }
            self.messages._event(message_id, "message.unsent_requeued", "local", evidence)
            self.bridge.store.audit(
                "message.unsent_requeued", "local", None, {"message_id": message_id, **evidence}
            )
            self._waiting(message_id, reason, observation)
        return True

    def resume_unsent(self, message_id):
        """Explicit internal repair of a proven pre-input failure, not automatic replay."""
        row = self.bridge.store.db.execute(
            "SELECT error,run_id FROM message_jobs WHERE message_id=?", (message_id,)
        ).fetchone()
        if not row or not self._queue_unsent(message_id, row["error"], row["run_id"], "failed"):
            raise BridgeError(
                "delivery_reconciliation_required", "An input may have occurred; do not resend"
            )
        self.messages.wake.set()

    def _preflight_failed(self, message_id, recipient, code):
        """Persist failures before claim; only connection setup can be retried safely."""
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT state,evidence FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            if not row or row["state"] != "queued":
                return
            previous = json.loads(row["evidence"])
            now = time.time()
            retry = previous.get("receiver_retry", {})
            first = retry.get("first_failure_at", now)
            attempts = retry.get("attempts", 0) + 1
            deadline = retry.get(
                "deadline", first + self.bridge.config.messaging.receivers[recipient].timeout
            )
            evidence = {
                "phase": "receiver_connect",
                "reason": code,
                "terminal_input_attempted": False,
                "receiver_retry": {
                    "first_failure_at": first,
                    "attempts": attempts,
                    "deadline": deadline,
                },
            }
            if True:  # Queues are off: no automatic connection retry.
                self._finish(message_id, "failed", evidence, code)
                return
            if self._deferred_unsent({"evidence": row["evidence"]}):
                # Keep the deferred-unsent markers (and their reason): the loop must still
                # pick this job up again, and the deadline below is then actually checked.
                evidence = {
                    **{
                        key: previous[key]
                        for key in (
                            "session_scope",
                            "waiting_for_visible_target",
                            "waiting_message",
                            "observation",
                            "observation_retry",
                            "reason",
                        )
                        if key in previous
                    },
                    **{k: v for k, v in evidence.items() if k != "reason"},
                    "receiver_reason": code,
                }
            evidence["waiting_for_receiver"] = True
            evidence["receiver_retry"]["next_attempt_at"] = min(
                deadline, now + min(30, 2 ** min(attempts, 5))
            )
            self.bridge.store.db.execute(
                "UPDATE message_jobs SET evidence=? WHERE message_id=?",
                (canonical(evidence), message_id),
            )
            self.messages._event(message_id, "message.waiting_for_receiver", "local", evidence)

    def _unexpected_dispatch_failure(self, message_id):
        """Never replay an unexpected fault after claim or expose exception contents."""
        with self.bridge.store.transaction():
            row = self.bridge.store.db.execute(
                "SELECT state,evidence FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            if not row or row["state"] not in {"queued", "running"}:
                return
            unclaimed = row["state"] == "queued"
            code = "receiver_preflight_failed" if unclaimed else "receiver_interrupted"
            evidence = {
                "reason": code,
                "phase": "receiver_preflight" if unclaimed else "receiver_claimed",
                "last_observation_sha256": digest(row["evidence"]),
            }
            if unclaimed:
                evidence["terminal_input_attempted"] = False
            self._finish(message_id, "failed" if unclaimed else "unknown", evidence, code)

    async def _dispatch_next(self, recipient=None, *, include_visible=True):
        # One oldest message per recipient: a busy Codex must not hide ready Grok.
        # A cutoff removes older rows from that contest so they are neither
        # dispatched nor able to hide a newer eligible message.
        cutoff = self.bridge.config.messaging.separate_managed_after
        rows = self.bridge.store.db.execute(
            "SELECT m.id,m.sender,m.recipient,m.created,m.acknowledged,m.idem,j.evidence "
            "FROM messages m "
            "JOIN message_jobs j ON j.message_id=m.id WHERE j.state='queued' "
            "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE "
            "h.queue_id='messages' AND h.item_id=m.id) "
            "AND (? IS NULL OR m.created>=?) "
            "AND (? IS NULL OR m.recipient=?) "
            "AND NOT EXISTS (SELECT 1 FROM messages older JOIN message_jobs q "
            "ON q.message_id=older.id WHERE q.state='queued' "
            "AND NOT EXISTS (SELECT 1 FROM queue_holds h WHERE "
            "h.queue_id='messages' AND h.item_id=older.id) "
            "AND (? IS NULL OR older.created>=?) "
            "AND older.recipient=m.recipient AND older.seq<m.seq "
            "AND (? = 1 OR (? IS NOT NULL AND older.created>=?) OR ("
            "json_extract(q.evidence, '$.waiting_for_visible_target') = 1 "
            "AND json_extract(q.evidence, '$.terminal_input_attempted') = 0))) "
            "ORDER BY m.seq LIMIT 17",
            (
                cutoff,
                cutoff,
                recipient,
                recipient,
                cutoff,
                cutoff,
                1 if include_visible else 0,
                cutoff,
                cutoff,
            ),
        ).fetchall()
        for row in rows:
            if row["acknowledged"] is None and time.time() - row["created"] > self.LATE_SECONDS:
                # Queues are off: a message that is not delivered promptly is discarded.
                self._discard_unsent(row["id"], "queue_disabled")
                continue
            if row["acknowledged"] is not None:
                # External ACK can close only this never-claimed delivery;
                # it never restarts a historical visible turn.
                self._claim(row["id"])
                continue
            if (
                not include_visible
                and self.bridge.config.visible_handoffs.enabled
                and not separate_managed_eligible(
                    self.bridge.config, row["created"], row["recipient"]
                )
                and not self._deferred_unsent(row)
            ):
                # Old visible backlog is inventory, never fresh authorization.
                # A deferred unsent message is delivered once the bound composer is ready.
                continue
            if self._deferred_unsent(row) and self._recipient_turn_open(row["recipient"]):
                continue
            observation_retry = json.loads(row["evidence"]).get("observation_retry")
            if observation_retry and time.time() < observation_retry.get("next_attempt_at", 0):
                # Bounded backoff for a technical observation failure: do not
                # re-probe faster than the capped exponential delay allows.
                continue
            if row["recipient"] not in self.bridge.config.messaging.receivers:
                continue
            try:
                if not self.bridge.store.can_claim(row["created"]):
                    continue
                if row["acknowledged"] is not None:
                    # Completes externally received work without a CLI turn.
                    self._claim(row["id"])
                    continue
                retry = json.loads(row["evidence"]).get("receiver_retry", {})
                now = time.time()
                if retry and now >= retry["deadline"]:
                    self._preflight_failed(row["id"], row["recipient"], "peer_connection")
                    continue
                if now < retry.get("next_attempt_at", 0):
                    continue
                if self.bridge.config.visible_handoffs.enabled and not separate_managed_eligible(
                    self.bridge.config, row["created"], row["recipient"]
                ):
                    try:
                        await self.bridge.visible_handoffs.dispatch_ready(
                            row["sender"], row["recipient"]
                        )
                    except BridgeError as exc:
                        if exc.code in self.WAIT_REASONS:
                            self._waiting(row["id"], exc.code, self.direct._observation(exc))
                            continue
                        observed = self.direct._observation(exc) or {}
                        if (
                            exc.code == "session_selection_changed"
                            and str(row["idem"]).startswith("team:")
                            and observed.get("state") in {"unknown", "stale"}
                        ):
                            # Unproven presence is not absence: a team ticket waits unsent.
                            self._waiting(row["id"], "visible_target_unknown", observed)
                            continue
                        # Missing/stale targets retain the existing explicit failure path.
                async with MCPClientPool(call_timeout=15) as pool:
                    await pool.connect(peer(self.bridge.config, row["recipient"]))
                    claimed = self._claim(row["id"])
                    if claimed:
                        await self._process(pool, *claimed)
                        return True
            except BridgeError as exc:
                self._preflight_failed(row["id"], row["recipient"], exc.code)
            except Exception:
                self._unexpected_dispatch_failure(row["id"])
        return False

    async def _loop(self):
        # Waiting for Codex's final reply must not prevent a ready Grok from
        # receiving delegated work. Aliases of one physical pane share an owner.
        locks = {}
        async with asyncio.TaskGroup() as group:
            for recipient in self.bridge.config.messaging.receivers:
                binding = self.bridge.config.visible_handoffs.bindings.get(recipient)
                target = (
                    ("pane", binding.pane_id)
                    if self.bridge.config.visible_handoffs.enabled and binding
                    else ("recipient", recipient)
                )
                group.create_task(
                    self._recipient_loop(recipient, locks.setdefault(target, asyncio.Lock()))
                )

    async def _recipient_loop(self, recipient, lock):
        fault_recorded = False
        while not self.stopping:
            self.messages.wake.clear()
            try:
                async with lock:
                    if self.stopping:
                        return
                    self._reconcile_recovered_handoffs(recipient)
                    dispatched = await self._dispatch_next(recipient, include_visible=False)
                fault_recorded = False
                if dispatched:
                    continue
            except Exception:
                # A storage/observation fault outside one row must not cancel siblings.
                # Cancellation itself remains a BaseException and still propagates.
                if not fault_recorded:
                    try:
                        with self.bridge.store.transaction():
                            self.bridge.store.audit(
                                "message.receiver_loop_failed",
                                recipient,
                                None,
                                {"reason": "receiver_loop_failed"},
                            )
                    except Exception:
                        pass  # The store itself may be unavailable; retry only the observation.
                    fault_recorded = True
            try:
                await asyncio.wait_for(self.messages.wake.wait(), 2)
            except TimeoutError:
                pass

    async def _process(
        self, pool, message, run_id, *, delivery_event=None, delivery_binding=None, interim=None
    ):
        message_id, recipient = message["id"], message["recipient"]
        limits = self.bridge.config.messaging
        receiver = limits.receivers[recipient]

        async def call(tool, arguments):
            result = await pool.call("daemon", tool, arguments)
            content = result.structuredContent
            if result.isError or not isinstance(content, dict) or content.get("error"):
                raise BridgeError("receiver_protocol", "Recipient MCP call was rejected")
            return content

        async def progress(evidence):
            with self.bridge.store.transaction():
                self.bridge.store.db.execute(
                    "UPDATE message_jobs SET evidence=? WHERE message_id=?",
                    (canonical(evidence), message_id),
                )
                self.messages._event(
                    message_id,
                    "message.agent_progress",
                    recipient,
                    {
                        "run_id": run_id,
                        "evidence_sha256": digest(evidence),
                    },
                )

        async def running(evidence):
            # For role-addressed visible messages this is the last
            # application-level check before SessionManager starts its input
            # path. Terminal.app still performs asynchronous native checks
            # afterward, so this narrows the race but cannot serialize an
            # external role writer with the physical paste.
            if delivery_event is not None:
                self.direct._verify_coordinator_route(message)
            with self.bridge.store.transaction():
                self.bridge.store.db.execute(
                    "UPDATE message_jobs SET started=COALESCE(started,?) WHERE message_id=?",
                    (time.time(), message_id),
                )
            if str(message["idem"]).startswith("team:"):
                # An acknowledgement (auto-ack, team ack) between the read-back and the input
                # ends this delivery: the agent already handled the message.
                current = self.bridge.store.db.execute(
                    "SELECT acknowledged FROM messages WHERE id=?", (message_id,)
                ).fetchone()
                if current is not None and current["acknowledged"] is not None:
                    raise BridgeError(
                        "acknowledged_before_input", "Acknowledged before any input; not typed"
                    )
            await progress(evidence)
            self.messages.mark_input_started(recipient, message_id)
            if delivery_event is not None:
                delivery_event.set()

        try:
            if str(message["idem"]).startswith("team:"):
                # Internal ticket: readers never see it, so read it back internally.
                claimed = self.messages.claim_receipt(recipient, message_id)
                if claimed is None:
                    raise BridgeError("receiver_delivery", "Message was consumed by another client")
                receipt = claimed["receipt"]
            else:
                delivered = await call(
                    "message_receive",
                    {
                        "after": message["seq"] - 1,
                        "limit": 1,
                        "conversation_id": message["conversation_id"],
                    },
                )
                if not delivered["messages"] or delivered["messages"][0]["id"] != message_id:
                    raise BridgeError("receiver_delivery", "Message was consumed by another client")
                receipt = delivered["messages"][0]["receipt"]
            separate_managed = separate_managed_eligible(
                self.bridge.config, message["created"], message["recipient"]
            )
            visible = self.bridge.config.visible_handoffs.enabled and not separate_managed
            # The body is the complete authorized input on every receiver route.
            # Routing, parent IDs and receipts stay in durable transport metadata.
            prompt = message["body"]
            if interim is None:  # a steer is not a new message
                prompt, _ = with_role(
                    self.bridge, recipient, prompt, limit=16384 if visible else 262144
                )
            if len(prompt) > 262144:
                raise BridgeError("payload_limit", "Receiver prompt exceeds the adapter limit")
            args = AgentInput(
                agent=recipient,
                prompt=prompt,
                cwd=receiver.cwd,
                timeout=receiver.timeout,
                wait_for_reply=bool(message["request_reply"]),
            )
            pinned = self.bridge.store.db.execute(
                "SELECT execution_cwd FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()
            if pinned is None or pinned[0] != receiver.cwd:
                raise BridgeError("receiver_scope_changed", "Claimed receiver worktree changed")
            policy = self.bridge.security.principal(recipient, "message.read")
            if interim is not None:
                from kirabridge.interim_message import execute as steer
                from kirabridge.session_manager import SessionInput

                result = await steer(
                    self.bridge,
                    {"id": run_id, "principal": message["sender"]},
                    SessionInput(**interim.model_dump(), text=prompt, intent="interim"),
                    recipient,
                    delivery_binding,
                    running,
                    progress,
                )
            else:
                result = await self.bridge.agents.execute(
                    {
                        "id": run_id,
                        "principal": message["sender"] if visible else recipient,
                        "visible_message_id": message_id if visible else None,
                    },
                    args,
                    policy,
                    running,
                    progress,
                    separate_managed=separate_managed,
                    **(
                        {"visible_binding": delivery_binding}
                        if delivery_binding is not None
                        else {}
                    ),
                )
            if not result.get("success"):
                await progress(result.get("evidence", {}))
                raise BridgeError("agent_failed", "Receiving agent did not complete successfully")
            if visible and result.get("scope") == "local_agent_turn":
                evidence = self._local_reply_evidence(message_id, run_id, result)
                with self.bridge.store.transaction():
                    self._finish(message_id, "completed", evidence)
                return
            if visible and result.get("scope") == "visible_input_delivery":
                # Native Paste+Return confirms delivery only. No protocol text
                # was injected, so do not invent a recipient ACK or final reply.
                evidence = {
                    **result.get("evidence", {}),
                    "run_id": run_id,
                    "session_scope": "existing_visible_terminal",
                    "completion_scope": "visible_input_delivery",
                    "agent_confirmed": False,
                    "agent_work_completion_verified": False,
                    "request_reply_satisfied": False,
                    "automatic_retry": False,
                }
                with self.bridge.store.transaction():
                    self._finish(message_id, "completed", evidence)
                return
            evidence = {
                **result.get("evidence", {}),
                "run_id": run_id,
                "session_scope": "existing_visible_terminal"
                if visible
                else "separate_managed_session",
                "response_sha256": digest(result.get("text", "")),
                "response_preview": result.get("text", "")[:320],
            }
            reply_id = None
            if message["request_reply"]:
                text = result.get("text", "")
                if not isinstance(text, str) or not text.strip():
                    raise BridgeError("agent_no_text", "Receiving agent returned no answer")
                bounded = text.encode()[: limits.max_body_bytes].decode("utf-8", "ignore")
                response = MessageSend(
                    recipient=message["sender"],
                    conversation_id=message["conversation_id"],
                    idempotency_key="auto-" + digest(message_id),
                    body=bounded,
                    reply_to=message_id,
                    request_reply=False,
                    kind="result" if message["kind"] == "work" else "answer",
                    # The original sender's live client owns this return path.
                    # Starting another receiver here can consume its awaited answer.
                    dispatch=False,
                )
                if visible:
                    reply = await call(
                        "message_get", {"message_id": result["evidence"]["reply_id"]}
                    )
                    if reply["reply_to"] != message_id or reply["recipient"] != message["sender"]:
                        raise BridgeError("reply_conflict", "Visible agent reply does not match")
                else:
                    reply = await call("message_send", {"message": response.model_dump()})
                assert reply["sender"] == recipient
                reply_id = reply["id"]
                evidence["response_truncated"] = len(text.encode()) > limits.max_body_bytes
            ack = await call("message_ack", {"message_id": message_id, "receipt": receipt})
            assert ack["acknowledged"] is not None
            with self.bridge.store.transaction():
                self._finish(message_id, "completed", evidence, reply_id=reply_id)
        except asyncio.CancelledError:
            with self.bridge.store.transaction():
                job = self.bridge.store.db.execute(
                    "SELECT message_id,run_id,evidence FROM message_jobs WHERE message_id=?",
                    (message_id,),
                ).fetchone()
                if (
                    delivery_event is not None
                    and delivery_event.is_set()
                    and self._reply_can_finish(job)
                ):
                    # Shutdown loses only the waiter, not the authenticated
                    # return path. Startup observes ACK/late reply without input.
                    raise
                observed = self.bridge.store.db.execute(
                    "SELECT evidence FROM message_jobs WHERE message_id=?", (message_id,)
                ).fetchone()[0]
                self._finish(
                    message_id,
                    "unknown",
                    {
                        "run_id": run_id,
                        "last_observation": json.loads(observed),
                    },
                    "receiver_interrupted",
                )
            raise
        except Exception as exc:
            if delivery_event is not None:
                self.direct.fail(message_id, exc)
                return  # One admission attempt; no pre-input requeue or replay.
            if (
                delivery_event is None
                and isinstance(exc, BridgeError)
                and self._queue_unsent(
                    message_id,
                    exc.code,
                    run_id,
                    "running",
                    observation=self.direct._observation(exc),
                )
            ):
                return  # Readiness changed before any input attempt.
            state = (
                "unknown"
                if isinstance(exc, UncertainExecution)
                or (isinstance(exc, BridgeError) and exc.code == "peer_unknown")
                else "failed"
            )
            # Preserve the last observed adapter/session evidence, never raw exception texts.
            observed = self.bridge.store.db.execute(
                "SELECT evidence FROM message_jobs WHERE message_id=?", (message_id,)
            ).fetchone()[0]
            with self.bridge.store.transaction():
                self._finish(
                    message_id,
                    state,
                    {
                        "run_id": run_id,
                        "last_observation": json.loads(observed),
                    },
                    exc.code if isinstance(exc, BridgeError) else "receiver_failed",
                )
