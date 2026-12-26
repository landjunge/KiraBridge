"""Explicit native edits are independent of readiness for a new worker assignment."""

import re
from typing import NamedTuple

from ._legacy_readiness import composer_field, composer_working, display_text, input_view


class Edit(NamedTuple):
    field: str
    working: bool
    rows: tuple[str, ...]


def field_rows(target, raw, field):
    """Retain prompt whitespace and continuation rows that echo matching normalizes."""
    text, _ = display_text(raw)
    if target in {"claude", "local"}:
        from .claude import composer

        return tuple(composer(text)[1])
    if target == "qwen":
        from .qwen import composer

        return composer(text).field
    if target == "opencode":
        from .opencode import composer

        frame = composer(text)
        return tuple(text.split("\n")[frame["start"] : frame["end"]])
    if target == "grok":
        rows = input_view(target, text).splitlines()
        end = next(i for i, line in enumerate(rows) if line.lstrip().startswith("╰"))
        return tuple(rows[: end + 1])
    if target == "codex":
        return tuple(input_view(target, text).split("\n")[: field.count("\n") + 1])
    if target in {"gemini", "copilot"}:
        from .extra_tui import match_composer

        return (match_composer(target, text)[1],)
    return (text.rstrip("\n").split("\n")[-1],)


def same_field(target, captured, edit):
    field = composer_field(target, captured)
    return bool(edit and field == edit.field and field_rows(target, captured, field) == edit.rows)


def edit_state(target, raw, binding, observation):
    protocol = observation.get("protocol")
    if (
        observation.get("state") in {"target_changed", "navigation_required", "starting"}
        or protocol is not None
        and protocol.get("state") not in {"working", "idle"}
    ):
        return None
    field = composer_field(target, raw)
    if field is None:
        return None
    working = (
        # A stale idle signal cannot make a visibly working composer idle.
        # Apply the active-turn policy even while the two indicators differ.
        observation.get("reason") == "protocol_display_disagree"
        or composer_working(target, raw, binding, protocol)
        or observation.get("state") == "working"
    )
    return Edit(field, working, field_rows(target, raw, field))


def describe_edit(target, raw, binding, observation, allow_interim):
    edit = edit_state(target, raw, binding, observation)
    if edit is None:
        return
    field, working = edit.field, edit.working
    observation.update(editable=True, draft_present=bool(field), input_active_turn=working)
    if target == "codex" and re.fullmatch(r"\[Pasted Content [0-9]+ chars?\]", field.strip()):
        observation["hidden_draft"] = True
        observation["preserve_draft_route"] = {
            "tool": "session_open",
            "tab_of": {"pane_id": binding.pane_id, "expected_pid": binding.expected_pid},
            "required": ["cwd", "argv", "task_id", "idempotency_key"],
            "instruction": "Keep this draft untouched. For separate work open a new tab "
            "with the inherited cwd and permitted CLI argv. Verify the new agent before sending.",
        }
    if working:
        observation["work_state"] = "working"
    if working and not allow_interim:
        observation["allowed_actions"] = [
            action
            for action in observation.get("allowed_actions", ())
            if action not in {"insert", "submit", "return", "interim_message"}
        ]
        return
    actions = observation.setdefault("allowed_actions", [])
    for action in ("insert", "return" if field else "submit"):
        if action not in actions:
            actions.append(action)
