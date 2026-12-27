"""One explicitly requested Escape on a captured, idle Claude input."""

import asyncio

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters.claude import composer, stable_footer
from kirabridge.cli_adapters.editing import edit_state, same_field


def idle_frame(raw):
    frame = composer(raw)
    if not frame:
        return None
    above, rows, footer = frame
    # A bounded session.read may cut off a different prefix of old scrollback.
    return above[-30:], rows, stable_footer(footer)


async def dismiss(bridge, task, args, binding, captured, view, current, running, progress):
    principal = task["principal"]
    if (
        not current
        or current.working
        or len(current.rows) != 1
        or not current.field
        or current.field.startswith(("[", "/"))
        or not same_field("claude", captured, current)
        or not idle_frame(captured)
        or idle_frame(captured) != idle_frame(view["text"])
    ):
        raise BridgeError("visible_input_changed", "Escape requires the same idle Claude field")
    approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
    await bridge.visible_handoffs.reconcile_target_reservations(
        principal, "claude", binding, explicit_return_task_id=task["id"], explicit_edit=True
    )
    status = dict(
        evidence_type="cli_navigation",
        pane_id=args.pane_id,
        expected_pid=args.expected_pid,
        agent_pid=args.expected_agent_pid,
        key="escape",
        navigation_key_sent=False,
        terminal_input_attempted=True,
        paste_event_sent=False,
        return_sent=False,
        automatic_retry=False,
    )
    await bridge.sessions.return_key(
        principal, approved, expected_screen=view["text"], before_transport=lambda: running(status)
    )
    sent = {**status, "navigation_key_sent": True}
    await progress(sent)
    bridge.tasks.input_policy.sent(principal, task["id"])
    for _ in range(3):
        after = await bridge.visible_handoffs.check_target(principal, "claude", binding)
        state = await bridge.visible_handoffs.binding_readiness(principal, "claude", binding, after)
        edit = edit_state("claude", after["text"], binding, state)
        if edit is not None and not edit.working and not edit.field and state.get("ready"):
            return dict(
                sent,
                input_kind="navigation",
                navigation_observed=True,
                semantic_action="dismiss_suggestion",
                submitted=False,
                execution_confirmed=False,
            )
        if not edit or edit.working or not same_field("claude", captured, edit):
            break
        await asyncio.sleep(0.06)
    raise UncertainExecution(
        "visible_navigation_unknown", "Escape sent once, empty input unconfirmed"
    )
