"""Deliver one explicitly addressed Codex follow-up without starting/stopping a turn.

The caller owns the durable task/message and records the attempt before native IO.
Never submit a draft to a CLI queue. No replay or process fallback.
"""

import asyncio
import hashlib
import json
import re

from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest
from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters._legacy_readiness import input_view
from kirabridge.cli_adapters.rendering import insertion_matches, verified_title_frames


def normalized_composer(raw):
    view = input_view("codex", raw)
    return re.sub(r"^([ \t]*)»", r"\1›", view, count=1)


def queue_frame(before, after):
    """Recognize only the final Codex hint row beneath the exact model row."""
    from kirabridge.cli_adapters._legacy_readiness import codex_model_footer

    old, new = before.split("\n"), after.split("\n")
    while old and not old[-1].strip():
        old.pop()
    while new and not new[-1].strip():
        new.pop()
    if not new or "tab to queue message" not in new[-1]:
        return None
    if len(new) < 3 or not codex_model_footer(new[-2].strip()):
        return None
    label = "tab to queue message"
    hint = "← for agents · ? for shortcuts"
    if len(old) < 3 or old[-2] != new[-2] or old[-3].strip() or new[-3] != old[-3]:
        return None
    if old[-1].startswith("  ← for agents · esc to interrupt"):
        from kirabridge.cli_adapters._legacy_readiness import streaming_footer

        if not streaming_footer(old[-3:]):
            return None
        hint = "← for agents · esc to interrupt"
    match = re.fullmatch(r"( *)" + label + r"( *)(Goal stalled \(/goal resume\))?", new[-1])
    if not match:
        return None
    if match[3]:
        expected = (match[1] + hint).ljust(len(new[-1]) - len(match[3])) + match[3]
        if len(new[-1]) != len(new[-3]) - 1 or old[-1] != expected:
            return None
    elif old[-1].strip() != hint:
        # 0.179 replaces the entire shortcut row including its warning count.
        if not re.fullmatch(
            r"  ← for agents · \? for shortcuts +⚠ [1-9][0-9]* warnings? · f2 to view", old[-1]
        ):
            return None
    # Undo only that known hint transition for the exact payload comparator.
    # The native key guard still receives the untouched, current screen.
    return "\n".join([*new[:-1], old[-1]])


async def execute(
    bridge,
    task,
    args,
    target,
    binding,
    running,
    progress,
    *,
    coordinator_return=False,
    explicit_edit=False,
):
    principal = task["principal"]
    policy = bridge.security.principal(principal, "agent.execute")
    bridge.security.principal(principal, "session.input")
    bridge.security.principal(principal, "terminal.execute")
    if target != "codex" or target not in policy.agents:
        raise BridgeError("agent_denied", "Interim steering requires the selected Codex agent")
    if not bridge.config.visible_handoffs.allow_interim_messages:
        raise BridgeError("interim_messages_disabled", "The user disabled interim messages")
    if args.expected_agent_pid != binding.agent_pid:
        raise BridgeError("visible_target_changed", "The explicitly addressed agent changed")
    if args.text.lstrip().startswith("/") or any(
        ord(c) < 32 and c not in "\n\t" for c in args.text
    ):
        raise BridgeError(
            "invalid_arguments", "Interim messages contain text, not commands or keys"
        )
    adapter = adapter_for(target)
    async with bridge.sessions.agent_selection(principal, target, binding):
        selection = bridge.sessions.current_selection()
        if not selection or not selection[2]:
            raise BridgeError(
                "interim_transport_unavailable", "No identity-bound steering transport"
            )
        # One short input transaction; an already running agent turn is not this lock.
        async with bridge.sessions.input_selection(
            principal, args.pane_id, args.expected_pid
        ) as selected:
            if not bridge.sessions.binding_matches(selected, binding, target):
                raise BridgeError("visible_target_changed", "Exact destination changed")
            # Preserve uncertain/incomplete earlier inputs. A delivered running
            # handoff is allowed and remains completely unchanged by this message.
            for row in bridge.store.db.execute(
                "SELECT binding FROM visible_handoffs WHERE state IN "
                "('planned','inserting','inserted','submitting','unknown')"
            ):
                original = json.loads(row[0])
                if original.get("pane_id") == binding.pane_id:
                    raise BridgeError("visible_target_busy", "Earlier input needs reconciliation")
            # Use the same bounded, identity-bound observation as session.read.
            # A transient renderer frame may be observed again before any input;
            # this never repeats a paste or re-admits an existing failed task.
            for attempt in range(3):
                output = await bridge.visible_handoffs.check_target(principal, target, binding)
                state = await bridge.visible_handoffs.binding_readiness(
                    principal, target, binding, output
                )
                if state.get("reason") == "unrecognized_footer_or_dialog":
                    (frame,) = await verified_title_frames(bridge, binding, output["text"])
                    if frame != output["text"]:
                        state = await bridge.visible_handoffs.binding_readiness(
                            principal, target, binding, {**output, "text": frame}
                        )
                await progress(
                    {
                        "evidence_type": "codex_interim_preflight",
                        "terminal_input_attempted": False,
                        "automatic_retry": False,
                        "observation": state,
                        "screen_sha256": hashlib.sha256(output["text"].encode()).hexdigest(),
                        "observation_attempt": attempt + 1,
                    }
                )
                editable = (
                    explicit_edit and state.get("editable") and state.get("input_active_turn")
                )
                if (
                    editable
                    or state.get("interim_ready")
                    or (coordinator_return and state.get("ready") and state.get("input_empty"))
                ):
                    before = output["text"]
                    break
                if state.get("state") not in {"unknown", "working"} or attempt == 2:
                    error = BridgeError("visible_target_not_ready", state["reason"])
                    error.observation = state
                    raise error
                await asyncio.sleep(0.1)
            if explicit_edit and args.expected_cursor:
                from kirabridge.cli_adapters.editing import edit_state
                from kirabridge.session_input_router import check_input_cursor

                check_input_cursor(
                    bridge,
                    principal,
                    args,
                    target,
                    before,
                    edit_state(target, before, binding, state),
                )
            guard = target if editable else True
            approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
            await adapter.preflight_input(
                bridge.sessions, binding, approved.text, {"text": before}, composer_only=guard
            )
            evidence = {
                "evidence_type": "codex_interim_message",
                "pane_id": binding.pane_id,
                "expected_pid": binding.expected_pid,
                "agent_pid": binding.agent_pid,
                "payload_sha256": digest(approved.text),
                "native_route": "existing_terminal_codex_enter_steer",
                "app_server_steer": "not_bound",
                "new_agent_turn": bool(state.get("ready")),
                "interrupt_sent": False,
                "automatic_retry": False,
                "terminal_input_attempted": True,
            }
            bridge.sessions.require_current_catalog(binding.pane_id)
            await running({**evidence, "phase": "inserting", "return_sent": False})
            bridge.sessions.require_input_access(principal, binding.pane_id)
            transport_result = await bridge.sessions.terminal_app.insert(
                binding.pane_id,
                approved.text,
                identity_guard=selection[2],
                expected_screen=before,
                agent_target=target,
                composer_only=guard,
                capture_echo=True,
            )
            # Private, transaction-local observation. Never persist or return the screen.
            echo = transport_result.get("echo") if isinstance(transport_result, dict) else None
            after = (
                echo["screen"] if echo else await bridge.sessions.terminal_app.read(binding.pane_id)
            )
            if editable and state["draft_present"]:
                if not insertion_matches(target, before, after, approved.text):
                    raise UncertainExecution(
                        "visible_insert_unknown", "Draft change unverified; no Return"
                    )
                evidence.update(paste_event_sent=True, insertion_verified=True)
                await progress({**evidence, "phase": "draft_preserved", "return_sent": False})
                bridge.tasks.input_policy.sent(principal, task["id"])
                return {
                    "input_kind": "interim_message",
                    "submitted": False,
                    "return_sent": False,
                    "paste_event_sent": True,
                    "input_handed_to_transport": True,
                    "insertion_verified": True,
                    "requires_explicit_return": True,
                    "draft_preserved": True,
                    "agent_confirmed": False,
                    "execution_confirmed": False,
                }
            columns = (
                echo["columns"]
                if echo
                else await bridge.sessions.terminal_app.input_columns(
                    binding.pane_id,
                    identity_guard=selection[2],
                    expected_screen=after,
                    composer_only=guard,
                )
            )

            def verify(old, new):
                previous = normalized_composer(old)
                current = normalized_composer(new)
                queued = queue_frame(previous, current)
                if "tab to queue message" in current and not queued:
                    return False, None
                return adapter.insertion_observed(
                    queued or current, approved.text, previous, columns=columns
                ), queued

            exact, queued = verify(before, after)
            if editable and not exact and "tab to queue message" not in normalized_composer(after):
                exact = insertion_matches(target, before, after, approved.text)
            if not exact:
                frames = await verified_title_frames(bridge, binding, before, after)
                if frames != (before, after):
                    exact, queued = verify(*frames)
            if not exact:
                raise UncertainExecution(
                    "visible_insert_unknown", "Interim paste unverified; no Return"
                )
            evidence.update(paste_event_sent=True, insertion_verified=True)
            await progress({**evidence, "phase": "inserted", "return_sent": False})
            if queued and not (
                explicit_edit
                and args.intent == "interim"
                and state.get("input_empty")
                and state.get("interim_ready")
                and state.get("state") == "working"
                and re.fullmatch(r" {20,4096}", queued.splitlines()[-3])
                and after.rstrip().endswith("\n  tab to queue message")
            ):
                raise UncertainExecution(
                    "visible_insert_unknown", "Codex offers only a queue. No Tab or Return sent"
                )
            # Coordinator return validates the exact writer and current turn here.
            await progress({**evidence, "phase": "submitting", "return_sent": False})
            try:
                bridge.sessions.require_input_access(principal, binding.pane_id)
            except BridgeError as cause:
                error = UncertainExecution(
                    "visible_insert_unknown", "Interim text may remain in the composer; no Return"
                )
                error.provider_error = {
                    "cause_code": cause.code,
                    "paste_observed": True,
                    "return_sent": False,
                    "automatic_retry": False,
                }
                raise error from cause
            guards = {
                "identity_guard": selection[2],
                "expected_screen": after,
                "composer_only": True if queued else guard,
            }
            terminal = bridge.sessions.terminal_app
            await terminal.press_return(binding.pane_id, **guards)
            evidence.update(return_sent=True, tab_sent=False)
            await progress({**evidence, "phase": "sent"})
    bridge.tasks.input_policy.sent(principal, task["id"])
    return {
        "success": True,
        "scope": "visible_input_delivery",
        "input_kind": "interim_message",
        "submitted": True,
        "insertion_verified": True,
        "return_sent": True,
        "tab_sent": False,
        "evidence": evidence,
        "agent_confirmed": False,
        "work_continues": "not_interrupted_by_transport",
        "acceptance_observed": False,
        "response_observed": False,
    }
