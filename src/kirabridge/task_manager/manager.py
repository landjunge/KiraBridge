from __future__ import annotations

import asyncio
import logging
import time
import uuid
from hashlib import sha256
from pathlib import Path
from typing import Awaitable, Callable

from kirabridge.bridge_core.config import Config
from kirabridge.bridge_core.models import (
    BridgeError,
    NativeFailureEvidence,
    State,
    TaskRequest,
    UncertainExecution,
    canonical,
    digest,
)
from kirabridge.operations import OPERATIONS
from kirabridge.platform_adapters import RuntimeLock
from kirabridge.security_manager import SecurityManager, request_hash
from kirabridge.task_manager.failure import normalize_failure
from kirabridge.task_manager.store import Store

Executor = Callable[[dict, Callable, Callable], Awaitable[dict]]


class TaskManager:
    def __init__(
        self,
        config: Config,
        store: Store,
        security: SecurityManager,
        executor: Executor,
        preflight=None,
        runtime=None,
    ):
        self.config, self.store, self.security, self.executor = config, store, security, executor
        self.owner = str(uuid.uuid4())
        self.lock = RuntimeLock(config.state_path / "dispatcher.lock.runtime")
        self.workers: list[asyncio.Task] = []
        self.wake = asyncio.Event()
        self._observers: dict[str, set[asyncio.Event]] = {}
        self.preflight = preflight
        self.runtime = runtime
        self.maintenance = None
        from kirabridge.session_input_policy import SessionInputPolicy

        self.input_policy = SessionInputPolicy(config, store, security)
        from kirabridge.task_manager.direct import NativeAdmission

        self.native = NativeAdmission(self)

    def requires_credential_session(self, operation: str, agent) -> bool:
        if operation != "agent.execute" or not isinstance(agent, str):
            return False
        config = self.config.agents.get(agent)
        return bool(
            config
            and config.kind == "openrouter_api"
            and config.openrouter_credential_routes is not None
        )

    def _bound_credential_session(self, task_id: str, principal: str):
        return self.store.db.execute(
            "SELECT s.session_id FROM task_credential_sessions s "
            "JOIN tasks t ON s.task_id=t.id WHERE s.task_id=? AND t.principal=?",
            (task_id, principal),
        ).fetchone()

    def credential_session(self, task_id: str, principal: str) -> str | None:
        row = self._bound_credential_session(task_id, principal)
        if row and self._credential_session_active(principal, row[0]):
            return row[0]
        return None

    def authorize_credential_session(self, task: dict) -> None:
        named = self.requires_credential_session(task["operation"], task["args"].get("agent"))
        principal = task["principal"]
        bound = self._bound_credential_session(task["id"], principal)
        if named or bound is not None:
            if (
                not named
                or bound is None
                or not self._credential_session_active(principal, bound[0])
            ):
                raise BridgeError(
                    "credential_session_conflict", "Original task session and route are required"
                )
        order = task["args"].get("housekeeper_order")
        if order is not None:
            self._authorize_housekeeper(
                principal, bound[0] if bound else None, order, task["id"], named
            )

    def _authorize_housekeeper(self, principal, session, order_id, task_id, named):
        from kirabridge.roles import housekeeper_assignment

        stable_id = "kiros-order-" + sha256(f"{principal}\0{order_id}".encode()).hexdigest()
        if (
            not named
            or stable_id != task_id
            or not session
            or housekeeper_assignment(self.config.roles, principal, session) is None
        ):
            raise BridgeError(
                "housekeeper_order_denied", "The bound Hausmeister session and order are required"
            )

    def _credential_session_active(self, principal: str, session: str) -> bool:
        from kirabridge.session_identity import reporter_identity

        try:
            return reporter_identity(self.store, principal, session) is not None
        except BridgeError:
            return False

    def enqueue(
        self,
        principal: str,
        request: TaskRequest,
        approval: str,
        *,
        attempt: int = 1,
        pending: bool = False,
        completion_target: str | None = None,
        credential_session: str | None = None,
    ) -> dict:
        from kirabridge.completion_manager import valid_target

        if completion_target is not None:
            valid_target(completion_target)
        self.security.principal(principal, request.operation)
        effective = self.security.authorize(
            principal, request.operation, text=request.arguments.get("text")
        )
        automatic = effective["automatic"] and not approval
        pending = pending and not automatic
        self.input_policy.expire()
        buffered = effective["buffer_enabled"]
        held = effective["buffer_required"]
        if held:
            pending = True
        if request.api_version != "1":
            raise BridgeError("api_version", "Unsupported API version")
        if len(canonical(request.model_dump()).encode()) > self.config.max_task_bytes:
            raise BridgeError("payload_limit", "Task exceeds configured byte limit")
        requires_session = self.requires_credential_session(
            request.operation, request.arguments.get("agent")
        )
        order = (
            request.arguments.get("housekeeper_order")
            if request.operation == "agent.execute"
            else None
        )
        with self.store.transaction():
            existing = self.store.db.execute(
                "SELECT id,request_hash,state FROM tasks WHERE principal=? AND idem=?",
                (principal, request.idempotency_key),
            ).fetchone()
            if existing:
                if existing["request_hash"] != request_hash(request):
                    raise BridgeError(
                        "idempotency_conflict", "Idempotency key belongs to a different request"
                    )
                bound = self._bound_credential_session(existing["id"], principal)
                if requires_session or bound is not None:
                    if (
                        bound is None
                        or not self._credential_session_active(principal, bound[0])
                        or (not approval and credential_session != bound[0])
                    ):
                        raise BridgeError(
                            "credential_session_conflict", "Original task session is required"
                        )
                if order is not None:
                    self._authorize_housekeeper(
                        principal,
                        bound[0] if bound else None,
                        order,
                        existing["id"],
                        requires_session,
                    )
                route = self.store.db.execute(
                    "SELECT target FROM completion_routes WHERE task_id=?", (existing["id"],)
                ).fetchone()
                if completion_target is not None and completion_target != (
                    route[0] if route else "default"
                ):
                    raise BridgeError(
                        "completion_route_conflict", "Original return target is fixed"
                    )
                if credential_session is not None:
                    scope = self.store.db.execute(
                        "SELECT session_id FROM task_credential_sessions WHERE task_id=?",
                        (existing["id"],),
                    ).fetchone()
                    if scope is None or scope[0] != credential_session:
                        raise BridgeError(
                            "credential_session_conflict", "Original credential session is fixed"
                        )
                if approval and existing["state"] == State.CREATED:
                    self.store.assert_accepting()
                    if request.task_id != existing["id"]:
                        raise BridgeError("review_conflict", "Use the original pending task ID")
                    if self.input_policy.waiting(existing["id"]):
                        self.input_policy.release(principal, request, approval)
                    else:
                        # A prepared non-input task already owns its immutable
                        # request and queue slot. Consume the operator's exact
                        # grant atomically with the existing approval transition.
                        self.security.consume(principal, request, approval)
                    self._approve_in_transaction(existing["id"], "daniel_token")
                    self.native.submit(existing["id"])
                    self.wake.set()
                return self.store.get(existing["id"], principal)
            if requires_session and (
                credential_session is None
                or not self._credential_session_active(principal, credential_session)
            ):
                raise BridgeError(
                    "credential_session_required", "An authenticated task session is required"
                )
            if order is not None:
                self._authorize_housekeeper(
                    principal, credential_session, order, request.task_id, requires_session
                )
                if request.idempotency_key != request.task_id:
                    raise BridgeError(
                        "housekeeper_order_denied", "Reuse the original Hausmeister order key"
                    )
            self.store.assert_accepting(
                continuation_id=request.task_id,
                principal=principal,
                request_hash=request_hash(request),
                operation=request.operation,
            )
            if self.store.db.execute(
                "SELECT 1 FROM tasks WHERE id=?", (request.task_id,)
            ).fetchone():
                raise BridgeError("task_id_conflict", "Task identifier is already reserved")
            lane = OPERATIONS[request.operation].execution_class
            count = self.store.queued_count(lane)
            capacity = {
                "normal": self.config.max_queued,
                "read": self.config.max_read_queued,
                "stop": self.config.max_control_queued,
            }[lane]
            if count >= capacity:
                raise BridgeError("queue_full", "Queue capacity reached")
            if (
                request.operation == "agent.execute"
                and request.arguments.get("mac_codex_session") is not None
                and completion_target is None
            ):
                # A parent subscription belongs to a different task ID.
                raise BridgeError("missing_codex_target", "Specify this task's chat subscription")
            effective_target = completion_target or "default"
            if request.parent_id:
                if completion_target is None:
                    route = self.store.db.execute(
                        "SELECT target FROM completion_routes WHERE task_id=?", (request.parent_id,)
                    ).fetchone()
                    effective_target = route[0] if route else "default"
                parent = self.store.get(request.parent_id, principal)
                depth = 1
                while parent["parent_id"]:
                    depth += 1
                    if depth >= 32:
                        raise BridgeError("delegation_limit", "Delegation chain exceeds 32 tasks")
                    parent = self.store.get(parent["parent_id"], principal)
            if request.operation == "session.open" and request.arguments.get(
                "window_authorization"
            ):
                from kirabridge.session_manager import SessionOpen

                self.security.consume_window(
                    principal, request.task_id, SessionOpen.model_validate(request.arguments)
                )
            if not pending and not automatic:
                self.security.consume(principal, request, approval)
            now = time.time()
            self.store.db.execute(
                "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,agent,parent_id,"
                "state,created,updated,attempt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    request.task_id,
                    principal,
                    request.idempotency_key,
                    request_hash(request),
                    request.operation,
                    canonical(request.arguments),
                    request.arguments.get("agent")
                    if request.operation == "agent.execute"
                    else None,
                    request.parent_id,
                    State.CREATED if pending else State.QUEUED,
                    now,
                    now,
                    attempt,
                ),
            )
            self.store.db.execute(
                "INSERT INTO completion_routes(task_id,target) VALUES(?,?)",
                (request.task_id, effective_target),
            )
            if credential_session is not None:
                self.store.db.execute(
                    "INSERT INTO task_credential_sessions(task_id,session_id) VALUES(?,?)",
                    (request.task_id, credential_session),
                )
            for state in (State.CREATED,) if pending else (State.CREATED, State.QUEUED):
                evidence = {"persisted": True}
                if state == State.QUEUED and automatic:
                    evidence["approval_source"] = "principal_policy"
                self.store.db.execute(
                    "INSERT INTO events(task_id,at,state,evidence) VALUES(?,?,?,?)",
                    (request.task_id, now, state, canonical(evidence)),
                )
            if buffered:
                self.input_policy.stage(request, principal)
            self.store.audit(
                "task.requested" if pending else "task.queued",
                principal,
                request.task_id,
                {
                    "operation": request.operation,
                    "request_hash": request_hash(request),
                    "permission_decision": effective,
                },
            )
            if automatic and not held:
                self.store.audit(
                    "task.auto_approved",
                    principal,
                    request.task_id,
                    {
                        "source": "principal_policy",
                        "approval_mode": "automatic",
                        "operation": request.operation,
                        "request_hash": request_hash(request),
                    },
                )
        self.wake.set()
        if not pending:
            self.native.submit(request.task_id)
        return self.store.get(request.task_id, principal)

    def approve(
        self, task_id: str, *, expected_hash: str | None = None, source: str = "local_cli"
    ) -> dict:
        """Local operator authority only; deliberately not an MCP tool."""
        self.input_policy.expire()
        with self.store.transaction():
            task = self.store.get(task_id)
            actual_hash = self.store.db.execute(
                "SELECT request_hash FROM tasks WHERE id=?", (task_id,)
            ).fetchone()[0]
            if expected_hash is not None and expected_hash != actual_hash:
                raise BridgeError("review_conflict", "The reviewed request does not match")
            self.security.principal(task["principal"], task["operation"])
            if task["state"] != State.CREATED:
                raise BridgeError("state_conflict", "Only pending requests can be approved")
            if self.input_policy.waiting(task_id):
                request = TaskRequest(
                    task_id=task_id,
                    idempotency_key=task["idem"],
                    operation=task["operation"],
                    arguments=task["args"],
                    parent_id=task["parent_id"],
                )
                # An explicit click/CLI approval by the trusted local operator is the
                # separate step. Issue and consume its exact-task token atomically.
                token = self.security.grant_in_transaction(task["principal"], request)
                self.input_policy.release(task["principal"], request, token, source=source)
            self._approve_in_transaction(task_id, source)
        self.native.submit(task_id)
        self.wake.set()
        return self.store.get(task_id)

    def _approve_in_transaction(self, task_id, source):
        task = self.store.get(task_id)
        self.store.assert_accepting(operation=task["operation"])
        now = time.time()
        self.store.db.execute(
            "UPDATE tasks SET state='queued',updated=? WHERE id=?", (now, task_id)
        )
        self.store.db.execute(
            "INSERT INTO events(task_id,at,state,evidence) VALUES(?,?,?,?)",
            (
                task_id,
                now,
                State.QUEUED,
                canonical({"approval_source": source, "local_operator_approved": True}),
            ),
        )
        self.store.audit(
            "task.approved",
            task["principal"],
            task_id,
            {
                "source": source,
                "operation": task["operation"],
                "request_hash": self.store.db.execute(
                    "SELECT request_hash FROM tasks WHERE id=?", (task_id,)
                ).fetchone()[0],
            },
        )

    async def start(self) -> None:
        if self.workers:
            return
        self.lock.acquire()
        try:
            self.store.recover()
            self.native.start()
            self.workers = [
                asyncio.create_task(self._worker("normal")) for _ in range(self.config.concurrency)
            ]
            self.workers.extend(
                asyncio.create_task(self._worker("read"))
                for _ in range(self.config.read_concurrency)
            )
            # Read traffic never occupies the independently reserved stop worker.
            self.workers.append(asyncio.create_task(self._worker("stop")))
        except BaseException:
            self.lock.release()
            raise

    async def stop(self) -> None:
        await self.native.stop()
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        self.workers.clear()
        self.lock.release()

    async def _heartbeat(self, task_id: str) -> None:
        while True:
            await asyncio.sleep(self.config.lease_seconds / 3)
            try:
                self.store.db.execute(
                    "UPDATE tasks SET lease_until=? WHERE id=? AND lease_owner=? "
                    "AND state IN ('accepted','running')",
                    (time.time() + self.config.lease_seconds, task_id, self.owner),
                )
            except Exception:  # noqa: BLE001 - one failed renewal must not end the heartbeat
                # The next beat retries; the lease only lapses if every renewal fails.
                logging.getLogger(__name__).warning("lease renewal failed for %s", task_id)

    def managed_workers(self):
        """Only fixed operator-configured team workers may use the managed lane."""
        if not self.config.team.enabled:
            return ()
        return tuple(
            name
            for name, worker in self.config.team.workers.items()
            if worker.agent and worker.execution_scope == "separate_managed_session"
        )

    def native_principals(self):
        """Keep the canonical route and configured aliases out of the replay queue."""
        from kirabridge.permissions import direct_terminal_required

        return tuple(
            name
            for name in sorted(set(self.config.principals) | {"chatgpt"})
            if direct_terminal_required(self.config, name)
        )

    def is_sealed_managed_task(self, task):
        if (
            task.get("operation") != "agent.execute"
            or task.get("principal") not in self.managed_workers()
        ):
            return False
        worker = self.config.team.workers[task["principal"]]
        args = task.get("args", {})
        timeout = args.get("timeout", 300)
        if (
            args.get("agent") != worker.agent
            or args.get("local_tools", False)
            or not isinstance(args.get("cwd"), str)
            or Path(args["cwd"]).expanduser().absolute() != Path(worker.cwd).expanduser().absolute()
            or type(timeout) not in {int, float}
            or timeout > worker.timeout
        ):
            return False
        if not self.store.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='team_work'"
        ).fetchone():
            return False
        return (
            self.store.db.execute(
                "SELECT 1 FROM team_work w JOIN tasks t ON t.id=w.core_task_id "
                "WHERE t.id=? AND w.assignee=t.principal AND w.core_request_hash=t.request_hash "
                "AND w.core_request_hash IS NOT NULL",
                (task["id"],),
            ).fetchone()
            is not None
        )

    async def _worker(self, lane: str) -> None:
        fault_recorded = False
        while True:
            try:
                self.wake.clear()
                self.input_policy.expire()
                if self.maintenance:
                    self.maintenance()
                task = self.store.claim(
                    self.owner,
                    self.config.lease_seconds,
                    lane,
                    native_visible=self.config.visible_handoffs.enabled,
                    managed_workers=self.managed_workers(),
                    native_principals=self.native_principals(),
                    stale_seconds=self.config.queue_stale_seconds,
                )
                if task is not None:
                    await self._execute(task)
                    fault_recorded = False
                    continue
                try:
                    await asyncio.wait_for(self.wake.wait(), 2.0)
                except TimeoutError:
                    pass
                fault_recorded = False
            except asyncio.CancelledError:
                raise
            except Exception:
                logging.getLogger(__name__).warning(
                    "task worker loop failed; retrying after recovery delay"
                )
                if not fault_recorded:
                    try:
                        with self.store.transaction():
                            self.store.audit(
                                "task.worker_loop_failed",
                                "local",
                                None,
                                {"reason": "worker_loop_failed", "lane": lane},
                            )
                    except Exception:
                        pass  # The store may be the failing component; retry regardless.
                    fault_recorded = True
                await asyncio.sleep(1)

    async def _execute(self, task: dict) -> None:
        heartbeat = asyncio.create_task(self._heartbeat(task["id"]))
        observed_effect = False
        progress_count = 0
        mutating = OPERATIONS[task["operation"]].effect != "read"

        async def running(evidence):
            nonlocal observed_effect
            self.native.bind_selected_shell(task, evidence)
            observed_effect = mutating
            self.store.transition(task["id"], State.RUNNING, evidence, owner=self.owner)
            self.native.observe(task["id"], evidence)

        async def progress(evidence):
            nonlocal observed_effect, progress_count
            observed_effect = mutating
            progress_count += 1
            if progress_count > 256:
                raise UncertainExecution("progress_limit", "Task progress event limit reached")
            with self.store.transaction():
                now = time.time()
                updated = self.store.db.execute(
                    "UPDATE tasks SET evidence=?,updated=? WHERE id=? AND lease_owner=?",
                    (canonical(evidence), now, task["id"], self.owner),
                )
                if updated.rowcount != 1:
                    raise UncertainExecution("lease_lost", "Task progress no longer owned")
                current = self.store.get(task["id"], resolve_output=False)
                event = self.store.db.execute(
                    "INSERT INTO events(task_id,at,state,evidence) VALUES(?,?,?,?)",
                    (task["id"], now, current["state"], canonical(evidence)),
                )
                if evidence.get("event") == "codex_milestone":
                    from kirabridge.completion_manager import record_codex_progress

                    record_codex_progress(self.store, current, event.lastrowid)
                self.store.audit(
                    "task.progress",
                    task["principal"],
                    task["id"],
                    {"evidence_hash": digest(evidence)},
                )
            self.native.observe(task["id"], evidence)

        try:
            # Revalidate policy at dispatch time (config or grants may have changed).
            if self.preflight:
                try:
                    self.security.principal(task["principal"], task["operation"])
                    report = self.preflight(task)
                except BridgeError as exc:
                    report = {
                        "ready": False,
                        "operation": task["operation"],
                        "runtime": self.runtime,
                        "checks": [
                            {
                                "kind": "operation",
                                "resource_ref": digest(task["operation"]),
                                "ok": False,
                                "code": exc.code,
                            }
                        ],
                    }
                with self.store.transaction():
                    self.store.audit("task.preflight", task["principal"], task["id"], report)
                if not report["ready"]:
                    code = next(c["code"] for c in report["checks"] if not c["ok"])
                    raise BridgeError(code, "Task prerequisites missing; inspect diagnostic report")
            else:
                self.security.principal(task["principal"], task["operation"])
            result = await self.executor(task, running, progress)
            pending = result.get("session_handle_pending") is True
            if pending:
                state = State.UNKNOWN
                evidence = {
                    "reason": "session_handle_pending",
                    "side_effect_possible": True,
                    "automatic_retry": False,
                }
            else:
                state = State.COMPLETED if result.get("success", True) else State.FAILED
                evidence = result.get("evidence", {"operation_returned": True})
            failure = normalize_failure(result) if state == State.FAILED and not pending else None
            if failure is not None and failure["retry_safe"]:
                evidence = {**evidence, "safe_to_retry": True, "automatic_retry": False}
            self.store.transition(
                task["id"],
                state,
                evidence,
                result=result,
                error={"code": "session_handle_pending"} if pending else failure,
                owner=self.owner,
            )
        except asyncio.CancelledError:
            expired = task["id"] in self.native.expired
            self.store.transition(
                task["id"],
                State.FAILED if expired and not observed_effect else State.UNKNOWN,
                {
                    "reason": "native_admission_timeout" if expired else "dispatcher_shutdown",
                    "side_effect_possible": observed_effect,
                    "automatic_retry": False,
                    **({"terminal_input_attempted": False} if not observed_effect else {}),
                    "last_observation": self.store.get(task["id"])["evidence"],
                },
                error={"code": "native_admission_timeout" if expired else "dispatcher_shutdown"},
                owner=self.owner,
            )
            raise
        except Exception as exc:
            # Exception text from subprocesses, HTTP and validation may include secrets.
            code = exc.code if isinstance(exc, BridgeError) else "execution_error"
            native_failure = getattr(exc, "native_failure", None)
            # The worker maps this exact guard, before AXUIElementPerformAction.
            # A sent IPC request is not evidence that the guarded click ran.
            rejected_before_action = (
                isinstance(native_failure, NativeFailureEvidence)
                and task["operation"] == native_failure.operation == "accessibility.action"
                and code == "macos_element_changed"
                and native_failure.stage == "target_revalidation"
                and not native_failure.backend_effect_unknown
            )
            # These worker-budget errors are raised before TollGate commits a
            # limit. A failed or conflicting readback has its own uncertain code.
            if task["operation"] == "tollgate.worker_budget.set_limit" and code in {
                "tollgate_worker_budget_unbound",
                "tollgate_worker_budget_changed",
                "tollgate_worker_budget_refused",
                "tollgate_worker_budget_unavailable",
            }:
                rejected_before_action = True
            state = (
                State.UNKNOWN
                if isinstance(exc, UncertainExecution)
                or (observed_effect and not rejected_before_action)
                else State.FAILED
            )
            self.store.transition(
                task["id"],
                state,
                {
                    "exception_type": type(exc).__name__,
                    "provider_error": getattr(exc, "provider_error", None),
                    "safe_to_retry": state == State.FAILED
                    and not observed_effect
                    and not self.native.native(task),
                    "automatic_retry": False,
                    **(
                        {"native_failure": native_failure.model_dump()}
                        if isinstance(native_failure, NativeFailureEvidence)
                        else {}
                    ),
                    **({"terminal_input_attempted": False} if not observed_effect else {}),
                    "last_observation": self.store.get(task["id"])["evidence"],
                },
                error={"code": code},
                owner=self.owner,
            )
        finally:
            heartbeat.cancel()
            for observer in self._observers.pop(task["id"], ()):
                observer.set()
            await asyncio.gather(heartbeat, return_exceptions=True)

    async def wait_for_worker(self, task_id: str, delay: float):
        """A wakeup is only a hint. Callers must recheck durable state and rights."""
        event = asyncio.Event()
        observers = self._observers.setdefault(task_id, set())
        observers.add(event)
        try:
            async with asyncio.timeout(delay):
                await event.wait()
        except TimeoutError:
            pass
        finally:
            observers.discard(event)
            if not observers and self._observers.get(task_id) is observers:
                del self._observers[task_id]

    async def wait_delivery(self, task_id: str) -> dict:
        """Observe the original native attempt; never release historical work."""
        return await self.native.wait(task_id)

    def cancel_queued(self, principal: str, task_id: str) -> dict:
        self.security.principal(principal, "task.cancel")
        task = self.store.get(task_id, principal)
        if task["state"] not in {State.CREATED, State.QUEUED}:
            raise BridgeError(
                "state_conflict", "Only pending or queued tasks can be cancelled here"
            )
        self.store.transition(
            task_id,
            State.CANCELLED,
            {"cancelled_by_owner": True},
            expected_states={State.CREATED, State.QUEUED},
        )
        return self.store.get(task_id, principal)

    def reconcile(self, task_id: str, state: State, reference: str) -> dict:
        if state not in {State.COMPLETED, State.FAILED, State.CANCELLED} or not reference.strip():
            raise BridgeError(
                "reconciliation", "A terminal state and evidence reference are required"
            )
        if self.store.get(task_id)["state"] != State.UNKNOWN:
            raise BridgeError("state_conflict", "Only unknown tasks require reconciliation")
        self.store.transition(
            task_id, state, {"source": "local_operator_attestation", "reference": reference}
        )
        return self.store.get(task_id)

    def retry(self, principal: str, original_id: str, request: TaskRequest, approval: str) -> dict:
        original = self.store.get(original_id, principal)
        if original["state"] != State.FAILED or not original["evidence"].get("safe_to_retry"):
            raise BridgeError("unsafe_retry", "Retry requires proof that execution never started")
        if original["attempt"] >= 3:
            raise BridgeError("retry_limit", "At most three attempts are allowed")
        if (
            request.operation != original["operation"]
            or request.arguments != original["args"]
            or request.parent_id != original_id
        ):
            raise BridgeError(
                "retry_conflict", "Retry must preserve operation/arguments and link its parent"
            )
        return self.enqueue(principal, request, approval, attempt=original["attempt"] + 1)

    async def wait(self, principal: str, task_id: str, timeout: float = 30) -> dict:
        async with asyncio.timeout(timeout):
            while True:
                task = self.store.get(task_id, principal)
                if task["state"] not in {
                    State.CREATED,
                    State.QUEUED,
                    State.ACCEPTED,
                    State.RUNNING,
                }:
                    return task
                await asyncio.sleep(0.05)
