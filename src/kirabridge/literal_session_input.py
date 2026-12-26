"""Shared literal-input coordinator; legacy renderer exports delegate to adapters."""

import hashlib

from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.cli_adapters import adapter_for
from kirabridge.cli_adapters.editing import edit_state
from kirabridge.cli_adapters.rendering import (  # legacy imports, not dispatch policy
    _codex_cursor_words,
    _codex_renderer_suffix,
    _cwd_footer,
    _displays_cwd,
    _needs_cwd_proof,
    _same_bound_cwd_footer,
    _same_hint_warning_footer,
    _task_cwd,
    _without_empty_composer_hint,
    _without_viewport_padding,
    check_codex_paste_geometry,
    codex_full_row_widths,
    codex_payload_forms,
    codex_wrap_words,
    codex_wrapped_renderings,
    insertion_matches,
    replaced_suggestion,
    single_line_renderings,
)


def insertion_observed(target, raw, text, before, **options):
    return adapter_for(target).insertion_observed(raw, text, before, **options)


async def execute(
    bridge,
    task,
    args,
    target,
    binding,
    running,
    progress,
    *,
    verifier=insertion_observed,
    verifier_version="literal-widget-v3",
):
    from kirabridge.session_input_router import check_input_cursor

    principal = task["principal"]
    policy = bridge.security.principal(principal, "agent.execute")
    if target not in policy.agents:
        raise BridgeError("agent_denied", "Selected agent is not granted")
    bridge.security.principal(principal, "terminal.execute")
    adapter = adapter_for(target)

    def release():
        approved = bridge.tasks.input_policy.dispatch(principal, args, task["id"])
        if any(ord(c) < 32 and c not in "\n\t" for c in approved.text):
            raise BridgeError("invalid_arguments", "Literal input cannot contain terminal keys")
        if not adapter.allows_text(approved.text, approved.submit and not (edit and edit.field)):
            raise BridgeError("cli_action_unsupported", "This text action is not supported here")
        return approved

    async with bridge.sessions.agent_selection(principal, target, binding):
        navigation_dispatched = False
        approved = None
        literal = verifier is insertion_observed
        current = await bridge.visible_handoffs.check_target(principal, target, binding)
        state = await bridge.visible_handoffs.binding_readiness(principal, target, binding, current)
        edit = edit_state(target, current["text"], binding, state)
        check_input_cursor(bridge, principal, args, target, current["text"], edit)
        navigate = (
            args.submit
            and "return_to_input" in state.get("allowed_actions", [])
            and state.get("input_empty")
        )
        if (
            edit is None
            and not navigate
            and (args.expected_cursor or literal and state.get("ready"))
        ):
            raise BridgeError("visible_target_not_ready", "A current editable field is required")
        if args.intent == "interim":
            if args.expected_agent_pid != binding.agent_pid:
                raise BridgeError("visible_target_changed", "Selected CLI changed")
            if not edit or not edit.working or args.text.lstrip().startswith("/"):
                raise BridgeError("visible_target_not_ready", "No active message field")
        if edit and args.require_idle and not state.get("ready"):
            # The caller explicitly requested the stricter idle/empty contract.
            from kirabridge.visible_handoff import VisibleReadinessError

            raise VisibleReadinessError(state)
        if edit and edit.working:
            if args.require_idle:
                raise BridgeError("visible_target_working", "Caller requested an idle CLI")
            if not bridge.config.visible_handoffs.allow_interim_messages:
                raise BridgeError("interim_messages_disabled", "The user disabled interim messages")
        if navigate:
            from kirabridge.cli_navigation import return_to_input

            approved = release()
            await return_to_input(bridge, task, target, binding, current, state, running, progress)
            navigation_dispatched = True
            edit = None
        await bridge.visible_handoffs.reconcile_target_reservations(
            principal,
            target,
            binding,
            explicit_paste_task_id=task["id"],
            explicit_edit=edit is not None,
        )

        approved = approved or release()
        follow_evidence = {}
        if args.expected_agent_pid:
            from kirabridge.prompt_receipt import prior_echo_absent, selection_digest

            selection = bridge.sessions.current_selection()
            if selection and selection[2]:
                follow_evidence = {
                    "selection_digest": selection_digest(selection[2]),
                    "adapter": target,
                    "prior_echo_absent": prior_echo_absent(target, current["text"], approved.text),
                    "history_baseline": 1,
                }

        def evidence(**details):
            return {
                "evidence_type": "visible_literal_input",
                "terminal_input_attempted": True,
                "pane_id": args.pane_id,
                "expected_pid": args.expected_pid,
                "agent_pid": binding.agent_pid,
                "return_sent": False,
                "active_turn": bool(edit and edit.working),
                "interrupt_sent": False,
                "agent_confirmed": False,
                "automatic_retry": False,
                **follow_evidence,
                **details,
            }

        async def paste_attempted():
            await (progress if navigation_dispatched else running)(evidence(phase="inserting"))

        draft = bool(edit and edit.field)
        submit = args.submit and not draft
        before = (
            current
            if edit is not None
            else (
                await bridge.visible_handoffs.check_target(principal, target, binding, ready=True)
                if args.submit
                else None
            )
        )
        if before is not None and args.submit:
            await adapter.preflight_input(
                bridge.sessions,
                binding,
                approved.text,
                before,
                **({"composer_only": target} if edit and target == "codex" else {}),
            )
        before_cwd = (
            await _task_cwd(bridge.sessions, binding)
            if args.submit
            and adapter_for(target).capabilities.cwd_proof
            and before is not None
            and _needs_cwd_proof(before["text"])
            else None
        )
        result = await bridge.sessions.insert(
            principal,
            approved.model_copy(update={"submit": False}),
            before_transport=paste_attempted,
            **({"expected_edit": edit} if edit is not None else {}),
        )
        if result.get("clipped_candidate"):
            # A visible suffix never proves an insertion. Only the native bound
            # two-end proof may submit this exact fully authorized payload.
            if (
                target != "claude"
                or not args.submit
                or args.intent != "literal"
                or edit is None
                or edit.working
                or not literal
            ):
                raise UncertainExecution(
                    "visible_insert_unknown",
                    "Clipped draft needs full verification; no Return sent",
                )
            view = await bridge.visible_handoffs.check_target(principal, target, binding)
            await progress(evidence(phase="verifying_clipped_draft", paste_event_sent=True))
            proof = await bridge.sessions.press_verified_clipped_return(
                principal, approved, expected_screen=view["text"]
            )
            await progress(
                evidence(
                    phase="sent",
                    paste_event_sent=True,
                    insertion_verified=True,
                    return_sent=True,
                    verification={
                        "verifier_version": "claude-clipped-overlap-v1",
                        "expected_payload_sha256": hashlib.sha256(
                            approved.text.encode()
                        ).hexdigest(),
                        "full_clipped_payload_verified": True,
                    },
                )
            )
            bridge.tasks.input_policy.sent(principal, task["id"])
            return {
                **result,
                **proof,
                "prompt_binding": follow_evidence,
                "pane_id": args.pane_id,
                "expected_pid": args.expected_pid,
                "input_handed_to_transport": True,
                "submitted": True,
                "draft_preserved": False,
                "text_transferred": True,
                "insertion_verified": True,
                "requires_explicit_return": False,
                "acceptance_observed": False,
                "response_observed": False,
                "execution_confirmed": False,
                "scope": "verified full clipped input, one Return; no agent acknowledgement",
            }
        # A PID-bound agent prompt requests an insertion receipt even without
        # Return. Keep legacy unpinned paste-only calls free of geometry probes.
        verify_insertion = (
            args.submit
            or draft
            or (literal and edit is not None and args.expected_agent_pid is not None)
        )
        if verify_insertion:
            view = await bridge.visible_handoffs.check_target(principal, target, binding)
            # Claude Code only predicts a next prompt while it is idle.
            suggestion = (
                draft
                and not edit.working
                and replaced_suggestion(target, before["text"], view["text"], approved.text)
            )
            if suggestion:
                # What looked like a draft was never typed: finish as requested.
                draft, submit = False, args.submit
            exact = suggestion or (
                (literal or draft)
                and edit is not None
                and insertion_matches(target, before["text"], view["text"], approved.text)
            )
            verified = exact or (
                not draft and verifier(target, view["text"], approved.text, before["text"])
            )
            verifier_options = {}
            if (
                not verified
                and not draft
                and adapter_for(target).capabilities.softwrap
                and verifier is insertion_observed
            ):
                selection = bridge.sessions.current_selection()
                if selection and len(approved.text) <= 1000:
                    try:
                        columns = await bridge.sessions.terminal_app.input_columns(
                            args.pane_id,
                            identity_guard=selection[2],
                            expected_screen=view["text"],
                            **({"composer_only": target} if edit else {}),
                        )
                    except BridgeError:
                        columns = None
                    if columns is not None:
                        verifier_options["columns"] = columns
                        verified = verifier(
                            target, view["text"], approved.text, before["text"], **verifier_options
                        )
            if not draft and not verified and target == "codex" and verifier is insertion_observed:
                from kirabridge.cli_adapters.rendering import verified_title_frames

                old, new = await verified_title_frames(
                    bridge, binding, before["text"], view["text"]
                )
                if new != view["text"]:
                    verified = verifier(target, new, approved.text, old, **verifier_options)
            if not draft and not verified and before_cwd is not None:
                after_cwd = await _task_cwd(bridge.sessions, binding)
                if after_cwd == before_cwd:
                    verified = verifier(
                        target,
                        view["text"],
                        approved.text,
                        before["text"],
                        cwd=before_cwd,
                        **verifier_options,
                    )
            wrapped_kiros = False
            if edit is not None:
                latest = await bridge.visible_handoffs.binding_readiness(
                    principal, target, binding, view
                )
                after = edit_state(target, view["text"], binding, latest)
                # KirOS is a one-line REPL. Only this verified paste can prove
                # that rows below its prompt belong to the same input. Keep
                # arbitrary old transcript rows ineligible for standalone edits.
                wrapped_kiros = (
                    target == "kiros"
                    and literal
                    and verified
                    and not draft
                    and not after
                    and state.get("ready")
                    and latest.get("state") == "input_not_empty"
                    and latest.get("protocol") is None
                    and args.intent == "literal"
                )
                if (
                    submit
                    and not wrapped_kiros
                    and (
                        not after
                        or after.working
                        and (
                            args.require_idle
                            or not bridge.config.visible_handoffs.allow_interim_messages
                        )
                        or args.intent == "interim"
                        and not after.working
                    )
                ):
                    verified = False
            if verified and edit is not None and after and after.field and follow_evidence:
                from kirabridge.prompt_receipt import field_digest

                follow_evidence["field_digest"] = field_digest(after.rows)
            verification = {
                "verifier_version": verifier_version,
                "reason": "exact_widget_mismatch"
                if not verified
                else "suggestion_replaced"
                if suggestion
                else "exact_widget_match",
                "before_screen_sha256": hashlib.sha256(before["text"].encode()).hexdigest(),
                "after_screen_sha256": hashlib.sha256(view["text"].encode()).hexdigest(),
                "expected_payload_sha256": hashlib.sha256(approved.text.encode()).hexdigest(),
                "expected_payload_chars": len(approved.text),
                **({"observed_columns": verifier_options["columns"]} if verifier_options else {}),
            }
            if not verified:
                await progress(
                    evidence(
                        phase="insertion_unverified",
                        paste_event_sent=True,
                        insertion_verified=False,
                        verification=verification,
                    )
                )
                raise UncertainExecution(
                    "visible_insert_unknown", "Literal insertion not verified; no Return sent"
                )
            await progress(
                evidence(
                    phase="submitting" if submit else "draft_preserved" if draft else "inserted",
                    paste_event_sent=True,
                    insertion_verified=True,
                    verification=verification,
                )
            )
            # This transport checks both native identities and the exact screen
            # again. A menu after Return is a valid result; no agent ACK is due.
            if submit:
                await bridge.sessions.press_return(
                    principal,
                    args.pane_id,
                    args.expected_pid,
                    expected_screen=view["text"],
                    # Pin the complete buffer tail for a verified REPL wrap.
                    **({"composer_only": target} if edit is not None and not wrapped_kiros else {}),
                )
                result = {**result, "return_sent": True}
                await progress(
                    evidence(
                        phase="sent",
                        paste_event_sent=True,
                        return_sent=True,
                        insertion_verified=True,
                        verification=verification,
                    )
                )
    bridge.tasks.input_policy.sent(principal, task["id"])
    return {
        **result,
        "pane_id": args.pane_id,
        "expected_pid": args.expected_pid,
        "input_handed_to_transport": True,
        **({"prompt_binding": follow_evidence} if follow_evidence else {}),
        "submitted": submit,
        "draft_preserved": draft,
        "requires_explicit_return": draft or (verify_insertion and not submit),
        "text_transferred": True,
        "insertion_verified": verify_insertion,
        "acceptance_observed": False,
        "response_observed": False,
        "execution_confirmed": False,
        "scope": "literal terminal input; no agent work message or acknowledgement",
    }


__all__ = [
    "_without_viewport_padding",
    "_codex_renderer_suffix",
    "_without_empty_composer_hint",
    "_same_hint_warning_footer",
    "_cwd_footer",
    "_displays_cwd",
    "_same_bound_cwd_footer",
    "codex_wrap_words",
    "codex_wrapped_renderings",
    "_codex_cursor_words",
    "codex_full_row_widths",
    "check_codex_paste_geometry",
    "single_line_renderings",
    "codex_payload_forms",
    "_needs_cwd_proof",
    "_task_cwd",
    "insertion_observed",
    "execute",
]
