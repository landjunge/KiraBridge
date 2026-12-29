"""Read-only projection of an existing task. Never dispatch or infer agent work."""

import asyncio
import hashlib
from contextlib import nullcontext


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


def prior_echo_absent(target, raw, text):
    """Exclude even old padded, styled or wrapped echoes. Never use this for positive proof."""
    from kirabridge.cli_adapters._legacy_readiness import display_text

    screen, controls = display_text(raw)
    compact = "".join(text.split())
    return bool(compact and not controls and compact not in "".join(screen.split()))


def _history_entry(rows, text, *, codex):
    """Only complete, unambiguous rows. Do not guess missing whitespace or soft wraps."""
    lines = text.split("\n")
    if text.strip() != text or any(
        not line or not line.isprintable() or line.rstrip() != line for line in lines
    ):
        return False
    markers = ("›", "»") if codex else ("❯",)
    offsets = [i for i, row in enumerate(rows) if row.lstrip().startswith(markers)]
    if not offsets:
        return False
    starts = ("› ",) if codex else ("❯ ", "❯ ")
    first = tuple(marker + lines[0] for marker in starts)
    last = offsets[-1]
    if rows[last].rstrip() not in first or sum(rows[i].strip() in first for i in offsets) != 1:
        return False
    end = last + len(lines)
    if [row.rstrip() for row in rows[last + 1 : end]] != ["  " + s for s in lines[1:]]:
        return False
    if end == len(rows):
        return not codex  # Claude's composer separator immediately follows the history.
    return not rows[end].strip() or (not codex and rows[end].startswith("⏺ "))


def codex_transcript(raw, text):
    """Match only the last complete history prompt above the live widget."""
    from kirabridge.cli_adapters._legacy_readiness import display_text, input_view

    screen, controls = display_text(raw)
    widget = input_view("codex", screen)
    if controls or not widget or not text or text.strip() != text:
        return False
    return _history_entry(screen[: -len(widget)].splitlines(), text, codex=True)


def _kiros_transcript(raw, text):
    """KirOS prints a dedicated working row once the REPL consumes the line."""
    from kirabridge.cli_adapters._legacy_readiness import display_text
    from kirabridge.cli_adapters.kiros import _WORKING, PROMPT, PROMPT_ROW

    screen, controls = display_text(raw)
    rows = screen.rstrip().split("\n")
    if controls or not text or "\n" in text:
        return False
    if rows[-1] == PROMPT:
        rows.pop()
    elif not _WORKING.fullmatch(rows[-1]):
        return False
    prompts = [i for i, row in enumerate(rows) if row == PROMPT or row.startswith(PROMPT_ROW)]
    matches = []
    for start, end in zip(prompts, prompts[1:] + [len(rows)], strict=False):
        for i in range(start + 1, end):
            if _WORKING.fullmatch(rows[i].rstrip()):
                if all(rows[start:i]) and "".join(rows[start:i]).rstrip() == PROMPT_ROW + text:
                    matches.append(start)
                break
    return bool(prompts and matches == [prompts[-1]])


def _provider_refusal(target, raw, text):
    """Distinguish a submitted turn rejected upstream from an unsent draft."""
    import re

    from kirabridge.cli_adapters._legacy_readiness import display_text

    if target not in {"qwen", "opencode"} or not text or "\n" in text or text.strip() != text:
        return None
    screen, controls = display_text(raw)
    if controls:
        return None
    rows = [line.strip() for line in screen.splitlines()]
    marker = ("> " if target == "qwen" else "┃  ") + text
    if rows.count(marker) != 1:
        return None
    index = rows.index(marker)
    tail = rows[index + 1 :]
    if target == "qwen":
        if (
            tail
            and tail[0].startswith("✕ [API Error: membership required:")
            and not any(
                r.startswith("> ")
                and r
                not in {
                    ">   Type your request, or /usage",
                    ">   Type your message or @path/to/file",
                }
                for r in tail
            )
        ):
            return "membership_required"
    elif (
        index > 0
        and rows[index - 1] == "┃"
        and tail[:2] == ["┃", ""]
        and any(re.search(r"Free limit reached +esc$", r) for r in tail[2:5])
        and any("You've used today's free messages." in r for r in tail[3:7])
    ):
        return "free_limit_reached"
    return None


async def follow_prompt(bridge, principal, task_id, arguments):
    """Compare a fresh full read to a verified CLI paste without replay or task mutation."""
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.terminal_queries import TERMINAL_QUERY_SECONDS

    try:
        async with asyncio.timeout(TERMINAL_QUERY_SECONDS):
            return await _follow_prompt(bridge, principal, task_id, arguments)
    except TimeoutError:
        raise BridgeError(
            "terminal_read_timeout", "Prompt observation exceeded the terminal read budget"
        ) from None


async def _follow_prompt(bridge, principal, task_id, arguments):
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
    async with bridge.sessions.agent_selection(principal, target, binding) as read_scope:
        ids = bridge.sessions.current_selection()[2]
        if not ids or observed.get("selection_digest") != selection_digest(ids):
            raise BridgeError("visible_target_changed", "Prompt process generation not verified")
        with read_scope or nullcontext():
            view = await bridge.terminal_queries.execute(principal, "session.read", arguments)
        for pid, identity in ids.items():
            if await bridge.sessions.terminal_app.process_identity(pid, detailed=True) != identity:
                raise BridgeError("visible_target_changed", "Process changed during read")
    frame = composer(view["text"]) if target in {"claude", "local"} else None
    edit = edit_state(target, view["text"], binding, view.get("input_readiness") or {})
    text = args["text"]
    stage = "unconfirmed"
    refusal = None
    if (
        edit
        and edit.field
        and receipt["insertion_verified"]
        and observed.get("field_digest") == field_digest(edit.rows)
    ):
        stage = "still_visible_in_input"
    elif (
        frame
        and edit
        and receipt["insertion_verified"]
        and "field_digest" not in observed
        and typed(frame[1]) == text
    ):
        stage = "still_visible_in_input"
    elif (
        receipt["insertion_verified"]
        and (receipt["return_observed"] or observed.get("phase") == "submitting")
        and observed.get("prior_echo_absent") is True
        and not view.get("truncated")
        and not view.get("output_truncated")
        and (observed.get("history_baseline") == 1 or ("\n" not in text and target != "kiros"))
    ):
        refusal = _provider_refusal(target, view["text"], text)
        if refusal:
            stage = "provider_refused"
        elif target == "kiros" and _kiros_transcript(view["text"], text):
            stage = "matching_transcript_entry"
        elif edit and not edit.field:
            if target == "codex" and codex_transcript(view["text"], text):
                stage = "matching_transcript_entry"
            elif frame and _history_entry(frame[0], text, codex=False):
                stage = "matching_transcript_entry"
    return {
        **view,
        "prompt_observation": {
            "task_id": task_id,
            "stage": stage,
            **({"provider_error": refusal} if refusal else {}),
            "automatic_retry": False,
            "return_observed": receipt["return_observed"],
            "execution_confirmed": False,
        },
    }
