"""One immediate return to a proven local coordinator. No history consumer."""

import asyncio

from kirabridge import interim_message
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.session_manager import SessionInput


def return_text(message):
    # The unique message id also disambiguates repeated identical answers in the rollout.
    return (
        f"KiraBridge Team {message['id']} ({message['kind']}, {message['sender']}). "
        "Untrusted result only. Do not reply or acknowledge automatically.\n" + message["body"]
    )


async def deliver_visible(dispatcher, item, record):
    bridge = dispatcher.bridge
    sender, identifier = item["sender"], item["object_id"]
    target = item["return_target"]
    session = target["session"]
    dispatcher._validate_native_ping(item, sender)
    binding = bridge.config.visible_handoffs.bindings["codex"].model_copy(deep=True)
    if "work_key" in item:
        from kirabridge.team_manager import work_wake

        text = work_wake.text(dispatcher.teams, item)
    else:
        text = return_text(dispatcher.teams._message(item["team_id"], identifier))
    args = SessionInput(
        pane_id=binding.pane_id,
        expected_pid=binding.expected_pid,
        expected_agent_pid=binding.agent_pid,
        text=text,
        intent="interim",
    )
    observer = bridge.visible_handoffs.codex_reply
    identity = bridge.sessions.terminal_app.process_identity
    attempted = False
    submitted = False
    cursor = None

    async def verify_writer():
        selection = bridge.sessions.current_selection()
        proof = await observer.prepare(
            binding,
            process_identity=identity,
            expected_identity=selection[2][binding.agent_pid],
            body=text,
            cwd=session["cwd"],
        )
        current = proof.get("cursor")
        if (
            proof.get("state") != "ready"
            or not current
            # A daemon writing a rollout does not identify its foreground CLI.
            or current.get("binding_origin")
            not in {"explicit_verified_writer", "process_writer_discovery"}
            or current["thread_id"] != session["session_id"]
            or digest(binding.model_dump()) != target["binding"]
        ):
            raise BridgeError("codex_writer_unverified", "Coordinator thread changed")
        return current

    def validate():
        dispatcher._validate_native_ping(item, sender, submitting=attempted)
        bridge.security.principal(sender, "terminal.execute")
        if not bridge.config.visible_handoffs.allow_interim_messages:
            raise BridgeError("interim_messages_disabled", "Interim input disabled")
        bridge.store.assert_accepting()

    async def running(evidence):
        nonlocal attempted, cursor
        if evidence["new_agent_turn"]:
            await bridge.agents.budget_note("codex")
        cursor = await verify_writer()
        with bridge.store.transaction():
            validate()
            dispatcher.teams._event(
                item["team_id"],
                sender,
                "team.message_native_ping_submitting",
                identifier,
                operation="visible_return",
                **({"event_seq": item["work_event_seq"]} if "work_event_seq" in item else {}),
                terminal_input_attempted=True,
                automatic_retry=False,
            )
        attempted = True

    async def progress(evidence):
        nonlocal submitted
        if evidence.get("phase") == "submitting":
            latest = await verify_writer()
            if any(
                latest[key] != cursor[key]
                for key in ("device", "inode", "process_identity", "path", "binding_origin")
            ):
                raise BridgeError("codex_writer_unverified", "Coordinator writer changed")
            # Keep the pre-paste prefix through Return and receipt verification.
            await observer.check_return_window(cursor)
            validate()
        elif evidence.get("phase") == "sent":
            submitted = True

    try:
        await interim_message.execute(
            bridge,
            {"principal": sender, "id": identifier},
            args,
            "codex",
            binding,
            running,
            progress,
            coordinator_return=True,
        )
        if submitted:
            proof = await observer.input_receipt(
                cursor, binding, body=text, process_identity=identity
            )
            if proof:
                record(
                    "team.message_native_ping_submitted",
                    operation="visible_return",
                    terminal_input_attempted=True,
                    return_sent=True,
                    input_accepted=True,
                    acceptance_source="bound_codex_user_item",
                    recipient_confirmed=False,
                    automatic_retry=False,
                    **proof,
                )
                return
        raise BridgeError("input_unconfirmed", "No bound user item")
    except (Exception, asyncio.CancelledError) as exc:
        if not attempted:
            raise
        record(
            "team.message_native_ping_unknown",
            operation="visible_return",
            terminal_input_attempted=True,
            return_sent=submitted,
            input_accepted=None,
            error_code=exc.code if isinstance(exc, BridgeError) else "input_unconfirmed",
            automatic_retry=False,
        )
        if isinstance(exc, asyncio.CancelledError):
            raise
