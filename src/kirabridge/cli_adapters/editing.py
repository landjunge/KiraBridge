"""Explicit native edits are independent of readiness for a new worker assignment."""

from ._legacy_readiness import composer_field, composer_working


def edit_state(target, raw, binding, observation):
    protocol = observation.get("protocol")
    if (
        observation.get("state") in {"target_changed", "navigation_required", "starting"}
        or observation.get("reason") == "protocol_display_disagree"
        or protocol is not None
        and protocol.get("state") not in {"working", "idle"}
    ):
        return None
    field = composer_field(target, raw)
    if field is None:
        return None
    working = (
        composer_working(target, raw, binding, protocol) or observation.get("state") == "working"
    )
    return field, working


def describe_edit(target, raw, binding, observation, allow_interim):
    edit = edit_state(target, raw, binding, observation)
    if edit is None:
        return
    field, working = edit
    observation.update(editable=True, draft_present=bool(field), input_active_turn=working)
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
