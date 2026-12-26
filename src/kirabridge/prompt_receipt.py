"""Read-only projection of an existing task. Never dispatch or infer agent work."""

import hashlib


def prompt_receipt(task):
    args = task["args"]
    result = task.get("result") or {}
    evidence = task.get("evidence") or {}
    observed = (
        (task.get("result") or {}).get("prompt_binding")
        or evidence.get("last_observation")
        or evidence
    )
    state = task["state"]
    cause = (task.get("error") or {}).get("code")
    sent = result.get("return_sent") is True or observed.get("return_sent") is True
    verified = (
        result.get("insertion_verified") is True or observed.get("insertion_verified") is True
    )
    draft = result.get("requires_explicit_return") is True
    if state == "unknown":
        stage = "outcome_unknown"
    elif state != "completed":
        stage = observed.get("phase", state) if state == "running" else state
    elif draft and result.get("draft_preserved"):
        stage = "draft_preserved"
    elif sent:
        stage = "return_sent"
    elif verified:
        stage = "inserted"
    else:
        stage = "transport_completed"
    if state in {"created", "accepted", "running", "queued"}:
        follow = {"tool": "task_get", "task_id": task["id"]}
    else:
        follow = {
            "tool": "session_read",
            "pane_id": args["pane_id"],
            "expected_pid": args["expected_pid"],
        }
    if state in {"unknown", "completed"} and verified and observed.get("selection_digest"):
        follow["prompt_task_id"] = task["id"]
    return {
        "stage": stage,
        "cause": cause,
        "task_id": task["id"],
        "pane_id": args["pane_id"],
        "expected_pid": args["expected_pid"],
        "expected_agent_pid": args["expected_agent_pid"],
        "request_utf8_sha256": hashlib.sha256(args["text"].encode()).hexdigest(),
        "approval_required": state == "created",
        "transport_accepted": task.get("accepted") is not None,
        "insertion_verified": verified,
        "return_observed": sent,
        "requires_explicit_return": draft,
        "agent_acceptance_observed": result.get("agent_confirmed") is True
        or result.get("acceptance_observed") is True,
        "agent_response_observed": result.get("response_observed") is True,
        "follow": follow,
        "automatic_retry": False,
    }


def selection_digest(identities):
    import json

    return hashlib.sha256(json.dumps(sorted(identities.items())).encode()).hexdigest()


def field_digest(rows):
    import json

    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def codex_transcript(raw, text):
    """Match only the last complete single-line history prompt above the live widget."""
    from kirabridge.cli_adapters._legacy_readiness import display_text, input_view

    screen, controls = display_text(raw)
    widget = input_view("codex", screen)
    if controls or not widget or not text or text.strip() != text or len(text.splitlines()) != 1:
        return False
    rows = screen[: -len(widget)].splitlines()
    markers = [i for i, row in enumerate(rows) if row.lstrip().startswith(("›", "»"))]
    if not markers:
        return False
    last = markers[-1]
    return (
        last + 1 < len(rows)
        and not rows[last + 1].strip()
        and rows[last].rstrip() == "› " + text
        and sum(rows[i].strip() == "› " + text for i in markers) == 1
    )


async def follow_prompt(bridge, principal, task_id, arguments):
    """Compare a fresh full read to a verified CLI paste without replay or task mutation."""
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.cli_adapters.claude import composer, typed
    from kirabridge.cli_adapters.editing import edit_state

    task = bridge.task(principal, task_id)
    args = task["args"]
    receipt = task.get("prompt_delivery")
    evidence = task.get("evidence") or {}
    observed = (
        (task.get("result") or {}).get("prompt_binding")
        or evidence.get("last_observation")
        or evidence
    )
    if not receipt or any(args.get(k) != arguments.get(k) for k in ("pane_id", "expected_pid")):
        raise BridgeError("visible_target_changed", "Use the original prompt target")
    bridge.security.principal(principal, "session.inspect")
    selected = await bridge.sessions.handoff_selected(
        principal, args["pane_id"], args["expected_pid"]
    )
    target, binding = bridge.sessions.explicit_agent_binding(selected)
    if (
        target != observed.get("adapter", "claude")
        or not binding
        or binding.agent_pid != args["expected_agent_pid"]
    ):
        raise BridgeError("visible_target_changed", "CLI process changed")
    async with bridge.sessions.agent_selection(principal, target, binding):
        ids = bridge.sessions.current_selection()[2]
        if not ids or observed.get("selection_digest") != selection_digest(ids):
            raise BridgeError("visible_target_changed", "Prompt process generation not verified")
        view = await bridge.terminal_queries.execute(principal, "session.read", arguments)
        for pid, identity in ids.items():
            if await bridge.sessions.terminal_app.process_identity(pid, detailed=True) != identity:
                raise BridgeError("visible_target_changed", "Process changed during read")
    frame = composer(view["text"]) if target == "claude" else None
    edit = edit_state(target, view["text"], binding, view.get("input_readiness") or {})
    text = args["text"]
    stage = "unconfirmed"
    if (
        edit
        and edit.field
        and receipt["insertion_verified"]
        and observed.get("field_digest") == field_digest(edit.rows)
    ):
        stage = "still_visible_in_input"
    elif (
        target == "codex"
        and edit
        and not edit.field
        and receipt["insertion_verified"]
        and observed.get("prior_echo_absent") is True
        and codex_transcript(view["text"], text)
    ):
        stage = "matching_transcript_entry"
    elif (
        frame
        and edit
        and receipt["insertion_verified"]
        and text.strip() == text
        and "\n" not in text
    ):
        above, rows, _ = frame
        if "field_digest" not in observed and typed(rows) == text:
            stage = "still_visible_in_input"
        elif not typed(rows) and observed.get("prior_echo_absent") is True:
            prompts = [s.rstrip() for s in above if s.startswith(("❯ ", "❯ "))]
            if prompts and prompts[-1][2:] == text and sum(s[2:] == text for s in prompts) == 1:
                stage = "matching_transcript_entry"
    return {
        **view,
        "prompt_observation": {
            "task_id": task_id,
            "stage": stage,
            "automatic_retry": False,
            "return_observed": receipt["return_observed"],
            "execution_confirmed": False,
        },
    }
