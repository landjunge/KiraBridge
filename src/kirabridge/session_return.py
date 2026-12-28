"""Explicit Return on one observed native view, with no paste or agent-work message."""

import asyncio
from contextlib import AsyncExitStack

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters.editing import edit_state, same_field
from kirabridge.platform_adapters.terminal_app import DRAFT_KEYS
from kirabridge.visible_handoff import VisibleReadinessError


def return_readiness(target, raw, binding, protocol=None):
    """Legacy entry point; program semantics belong to the selected adapter."""
    from kirabridge.cli_adapters import adapter_for

    return adapter_for(target).return_readiness(raw, binding, protocol)


async def execute(bridge, task, args, running, progress):
    principal = task["principal"]
    input_kind = "observed_return"
    for capability in ("session.input", "session.inspect", "terminal.execute"):
        bridge.security.principal(principal, capability)
    expected = bridge.outputs.captured_input_view(
        principal, args.pane_id, args.expected_pid, args.expected_cursor
    )
    selected = await bridge.sessions.handoff_selected(principal, args.pane_id, args.expected_pid)
    if selected.get("transport") != "terminal_app":
        raise BridgeError("visible_terminal_required", "Return requires a visible native tab")
    target, binding = bridge.sessions.explicit_agent_binding(selected)
    if (binding.agent_pid if binding is not None else None) != args.expected_agent_pid:
        raise BridgeError("visible_target_changed", "Observed agent identity changed")
    async with AsyncExitStack() as stack:
        if target:
            policy = bridge.security.principal(principal, "agent.execute")
            if target not in policy.agents:
                raise BridgeError("agent_denied", "Selected agent is not granted")
            await stack.enter_async_context(
                bridge.sessions.agent_selection(principal, target, binding)
            )
            view = await bridge.visible_handoffs.check_target(principal, target, binding)
        else:
            view = await bridge.sessions.read(principal, args.pane_id, args.expected_pid)
        edit = None
        captured = expected
        if target:
            observed = await bridge.visible_handoffs.binding_readiness(
                principal, target, binding, view
            )
            current = edit_state(target, view["text"], binding, observed)
            if (
                args.key in {"enter", "right", *DRAFT_KEYS}
                and current
                and current[0]
                and not current[0].lstrip().startswith("/")
                and adapter_for(target).allows_text(current[0], True)
                and same_field(target, expected, current)
            ):
                if current[1] and not bridge.config.visible_handoffs.allow_interim_messages:
                    raise BridgeError(
                        "interim_messages_disabled", "The user disabled interim messages"
                    )
                edit = current
                expected = view["text"]
        if args.key in DRAFT_KEYS:
            # A read cursor pins the captured view, not a caret position. Send
            # exactly the requested physical key and never infer a text change.
            if (
                not target
                or target == "kiros"
                or edit is None
                or edit.working
                or len(edit.rows) != 1
                or not edit.field.strip()
                or edit.field.lstrip().startswith("[")
                or captured != view["text"]
                or observed.get("hidden_draft")
            ):
                raise BridgeError(
                    "visible_navigation_unsupported", "Edit requires an exact idle agent draft"
                )
            approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
            await bridge.visible_handoffs.reconcile_target_reservations(
                principal, target, binding, explicit_return_task_id=task["id"], explicit_edit=True
            )
            status = {
                "evidence_type": "cli_navigation",
                "terminal_input_attempted": True,
                "pane_id": args.pane_id,
                "expected_pid": args.expected_pid,
                "agent_pid": args.expected_agent_pid,
                "key": args.key,
                "navigation_key_sent": False,
                "return_sent": False,
                "automatic_retry": False,
            }
            await bridge.sessions.return_key(
                principal,
                approved,
                expected_screen=captured,
                before_transport=lambda: running(status),
                composer_only=target,
            )
            bridge.tasks.input_policy.sent(principal, task["id"])
            result = {
                **status,
                "navigation_key_sent": True,
                "input_kind": "navigation",
                "semantic_action": "draft_key",
                "submitted": False,
                "paste_event_sent": False,
                "execution_confirmed": False,
            }
            await progress(result)
            return result
        if target == "claude" and args.key == "escape":
            from kirabridge.claude_escape import dismiss

            return await dismiss(
                bridge, task, args, binding, captured, view, current, running, progress
            )
        if view["text"] != expected:
            raise BridgeError(
                "visible_input_changed", "The observed terminal view changed; read again"
            )
        if args.intent == "claude_dialog":
            from kirabridge.claude_dialog import execute_dialog

            if (
                target != "claude"
                or expected != view["text"]
                or observed.get("state") == "target_changed"
            ):
                raise BridgeError("visible_target_changed", "Observed Claude dialog changed")
            return await execute_dialog(bridge, task, args, binding, expected, running, progress)
        if target:
            if observed.get("state") == "target_changed":
                raise VisibleReadinessError(observed)
            readiness = return_readiness(target, expected, binding, observed.get("protocol"))
            verified_frame = expected
            if target == "codex" and readiness.get("reason") == "unrecognized_footer_or_dialog":
                from kirabridge.cli_adapters.rendering import verified_title_frames

                (frame,) = await verified_title_frames(bridge, binding, expected)
                if frame != expected:
                    verified_frame = frame
                    readiness = return_readiness(target, frame, binding, observed.get("protocol"))
            if args.key == "escape":
                from kirabridge.cli_navigation import return_to_input

                bridge.tasks.input_policy.dispatch(principal, args, task["id"])
                await return_to_input(
                    bridge, task, target, binding, view, observed, running, progress
                )
                bridge.tasks.input_policy.sent(principal, task["id"])
                return {
                    "pane_id": args.pane_id,
                    "expected_pid": args.expected_pid,
                    "input_kind": "navigation",
                    "semantic_action": "return_to_input",
                    "navigation_key_sent": True,
                    "navigation_observed": True,
                    "return_sent": False,
                    "paste_event_sent": False,
                    "execution_confirmed": False,
                    "automatic_retry": False,
                }
            # Claude's suggested text and a real one-line draft can have identical
            # plain terminal snapshots. Right is safe only on the exact idle,
            # nonempty composer captured by the caller. Never overwrite either.
            claude_right = (
                target == "claude"
                and edit is not None
                and not edit.working
                and len(edit.rows) == 1
                and not edit.field.lstrip().startswith("[")
                and args.expected_agent_pid is not None
            )
            if args.key == "right" and not claude_right:
                raise BridgeError(
                    "visible_navigation_unsupported",
                    "Right requires the exact idle Claude composer",
                )
            if claude_right:
                approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
                await bridge.visible_handoffs.reconcile_target_reservations(
                    principal,
                    target,
                    binding,
                    explicit_return_task_id=task["id"],
                    explicit_edit=True,
                )
                nav = approved.model_copy(update={"key": "right", "submit": False})
                status = {
                    "evidence_type": "cli_navigation",
                    "terminal_input_attempted": True,
                    "pane_id": args.pane_id,
                    "expected_pid": args.expected_pid,
                    "agent_pid": args.expected_agent_pid,
                    "key": "right",
                    "navigation_key_sent": False,
                    "return_sent": False,
                    "automatic_retry": False,
                }
                await bridge.sessions.return_key(
                    principal,
                    nav,
                    expected_screen=captured,
                    before_transport=lambda: running(status),
                    composer_only=target,
                )
                await progress({**status, "navigation_key_sent": True})
                # Right may accept a suggestion or move a real draft's cursor.
                # Neither observation proves submission. Recheck exact contents
                # and the binding before doing anything further.
                await asyncio.sleep(0.10)
                after = await bridge.visible_handoffs.check_target(principal, target, binding)
                state = await bridge.visible_handoffs.binding_readiness(
                    principal, target, binding, after
                )
                after_edit = edit_state(target, after["text"], binding, state)
                if (
                    after_edit is None
                    or after_edit.working
                    or not same_field(target, captured, after_edit)
                ):
                    raise UncertainExecution(
                        "visible_navigation_unknown",
                        "Claude composer changed after Right; no Return",
                    )
                await progress({**status, "navigation_key_sent": True, "navigation_observed": True})
                if args.key == "right":
                    bridge.tasks.input_policy.sent(principal, task["id"])
                    return {
                        **status,
                        "navigation_key_sent": True,
                        "navigation_observed": True,
                        "input_kind": "navigation",
                        "semantic_action": "accept_suggestion_or_move_cursor",
                        "submitted": False,
                        "paste_event_sent": False,
                        "execution_confirmed": False,
                    }
                expected = captured = after["text"]
                view, observed, edit = after, state, after_edit
                readiness = return_readiness(target, expected, binding, state.get("protocol"))
                verified_frame = expected
                navigation_dispatched = True
            elif readiness.get("return_requires_navigation"):
                from kirabridge.cli_navigation import return_to_input

                bridge.tasks.input_policy.dispatch(principal, args, task["id"])
                view, observed = await return_to_input(
                    bridge, task, target, binding, view, readiness, running, progress
                )
                expected = verified_frame = view["text"]
                readiness = return_readiness(target, expected, binding, observed.get("protocol"))
                navigation_dispatched = True
            else:
                navigation_dispatched = False
            if not readiness["ready"] and edit is None:
                raise VisibleReadinessError(readiness)
            if readiness.get("semantic_action") == "menu_confirmation":
                input_kind = "menu_confirmation"
            elif edit_state(target, verified_frame, binding, observed) is None:
                raise BridgeError(
                    "visible_target_not_ready", "A current editable field is required"
                )
            await bridge.visible_handoffs.reconcile_target_reservations(
                principal,
                target,
                binding,
                explicit_return_task_id=task["id"],
                explicit_edit=edit is not None,
            )
        if args.key in {"escape", "right"}:
            raise BridgeError(
                "visible_navigation_unsupported", "Navigation requires a program adapter"
            )
        approved = (
            args
            if target and navigation_dispatched
            else bridge.tasks.input_policy.dispatch(principal, args, task["id"])
        )

        def evidence(return_sent):
            return {
                "evidence_type": "visible_return_key",
                "terminal_input_attempted": True,
                "pane_id": args.pane_id,
                "expected_pid": args.expected_pid,
                "expected_cursor": args.expected_cursor,
                "agent_pid": args.expected_agent_pid,
                "key": "enter",
                "input_kind": input_kind,
                "paste_event_sent": False,
                "return_sent": return_sent,
                **(
                    {"navigation_key_sent": True, "navigation_observed": True}
                    if target and claude_right
                    else {}
                ),
                "agent_confirmed": False,
                "automatic_retry": False,
            }

        async def return_attempted():
            await (progress if target and navigation_dispatched else running)(evidence(False))

        result = await bridge.sessions.return_key(
            principal,
            approved,
            # Compare the native widget against the original capture. The
            # fresh observation can have new diagnostics, never a new draft.
            expected_screen=captured if edit else expected,
            before_transport=return_attempted,
            **({"composer_only": target} if edit else {}),
        )
        await progress(evidence(True))
    bridge.tasks.input_policy.sent(principal, task["id"])
    return {
        **result,
        **(
            {"navigation_key_sent": True, "navigation_observed": True}
            if target and claude_right
            else {}
        ),
        "key": "enter",
        "input_kind": input_kind,
        "pane_id": args.pane_id,
        "expected_pid": args.expected_pid,
        "input_handed_to_transport": True,
        "submitted": True,
        "execution_confirmed": False,
        "scope": "one Return key to the observed terminal view; no paste or agent acknowledgement",
    }
