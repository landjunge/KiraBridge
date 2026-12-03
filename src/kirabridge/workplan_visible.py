"""One immediate Workplan continuation into an exactly owned visible CLI."""

import time

from pydantic import BaseModel, PrivateAttr

from kirabridge.bridge_core.models import BridgeError, digest


class VisibleOwnerScope(BaseModel):
    _owner_backend: str | None = PrivateAttr(default=None)

    def with_owner_backend(self, backend):
        bound = self.model_copy()
        bound._owner_backend = backend
        return bound


async def finish_visible(
    bridge,
    target,
    turn,
    assigned_binding,
    event_current,
    transcript_matches,
    *,
    exact_empty=None,
):
    """Consume verified provider evidence with the existing literal Terminal route.

    Callers provide live owner, event-cursor and native transcript checks. They
    never pass a desired composer state, a target from the hook payload or an
    unauthenticated turn. A lost or ambiguous transport attempt is consumed.
    """
    from kirabridge.cli_adapters import PROCESS_ALIASES, adapter_for
    from kirabridge.permissions import decision
    from kirabridge.session_manager import SessionInput
    from kirabridge.workplan_loop import _DONE, _PENDING, CONTINUATION_TEXT

    binding = turn.binding
    principal = binding.principal
    agent = PROCESS_ALIASES.get(target, target)
    key = digest(["workplan-loop/v1", target, binding.session_id, turn.turn_id])
    receipt = {"turn_id": turn.turn_id, "accepted_at": turn.accepted_at}
    handoff = bridge.visible_handoffs
    terminal = bridge.config.visible_handoffs.bindings.get(target)
    if terminal is None or (terminal.pane_id, terminal.expected_pid, terminal.agent_pid) != (
        binding.pane_id,
        binding.expected_pid,
        binding.agent_pid,
    ):
        return None

    def recheck():
        current = handoff.fresh_pair(terminal)
        if (
            assigned_binding() != binding
            or bridge.config.visible_handoffs.bindings.get(target) != terminal
            or not event_current()
            or current is None
            or digest(current) != binding.generation
            or not transcript_matches()
        ):
            raise BridgeError("workplan_scope_changed", "Workplan turn or terminal changed")
        for capability in (
            "threaddesk.read",
            "session.inspect",
            "session.input",
            "terminal.execute",
        ):
            bridge.security.principal(principal, capability)
        if agent not in bridge.security.principal(principal, "agent.execute").agents:
            raise BridgeError("agent_denied", "Workplan CLI is no longer granted")
        if not all(
            decision(bridge.config, principal, operation, text=CONTINUATION_TEXT)["automatic"]
            for operation in ("agent.execute", "session.input")
        ):
            raise BridgeError("approval_required", "Workplan continuation has no automatic grant")
        bridge.store.assert_accepting()

    if turn.final_text is None:
        return None
    footer = turn.final_text.removesuffix(
        "\r\n" if turn.final_text.endswith("\r\n") else "\n"
    ).split("\n")[-1]
    if footer not in (_PENDING, _DONE):
        return None
    adapter = adapter_for(target)
    workplan = bridge.workplan_loop
    recheck()
    status = await workplan._read_status(principal, binding, receipt)
    recheck()
    if status is None:
        workplan._record(key, "status_unknown", principal, binding, turn.turn_id)
        return None
    state, entry_id, *_ = status
    outcome = (
        "paused"
        if state == "blocked"
        else "completed"
        if state == "completed" and footer == _DONE
        else "status_conflict"
        if state != "open" or footer != _PENDING
        else None
    )
    if outcome is not None:
        workplan._record(key, outcome, principal, binding, turn.turn_id, entry_id)
        return None

    sessions = bridge.sessions
    async with sessions.agent_selection(principal, target, terminal):
        observing = time.time()
        before = await handoff.check_target(principal, target, terminal, ready=True)
        ready_at = handoff.observed_ready_at(target, terminal)
        observation = adapter.observe(before["text"], terminal)
        if (
            ready_at is None
            or ready_at < observing
            or observation.get("ready") is not True
            or observation.get("input_empty") is not True
            or exact_empty is not None
            and not exact_empty(before["text"])
        ):
            raise BridgeError(
                "workplan_visible_not_ready", "No current native Workplan readiness proof"
            )
        await adapter.preflight_input(sessions, terminal, CONTINUATION_TEXT, before)
        if await workplan._read_status(principal, binding, receipt) != status:
            raise BridgeError("workplan_status_changed", "Workplan status changed")
        recheck()
        if sessions.lock.locked():
            raise BridgeError("session_busy", "Terminal operation is already in progress")

        async def before_transport():
            recheck()
            if not workplan._record(
                key, "attempt_unknown", principal, binding, turn.turn_id, entry_id
            ):
                raise BridgeError("workplan_already_decided", "Workplan turn already decided")

        await sessions.insert(
            principal,
            SessionInput(
                pane_id=terminal.pane_id,
                expected_pid=terminal.expected_pid,
                text=CONTINUATION_TEXT,
                submit=False,
            ),
            before_transport=before_transport,
        )
        after = await handoff.check_target(principal, target, terminal)
        if not adapter.insertion_observed(after["text"], CONTINUATION_TEXT, before["text"]):
            raise BridgeError("visible_insert_unknown", "Workplan insertion was not observed")

        async def before_return():
            if await workplan._read_status(principal, binding, receipt) != status:
                raise BridgeError(
                    "workplan_status_changed", "Workplan status changed before Return"
                )
            recheck()

        if sessions.lock.locked():
            raise BridgeError("session_busy", "Terminal operation is already in progress")
        result = await sessions.press_return(
            principal,
            terminal.pane_id,
            terminal.expected_pid,
            expected_screen=after["text"],
            before_transport=before_return,
        )
        if result.get("return_sent") is True:
            workplan._settle(key, "sent", principal)
        return result
