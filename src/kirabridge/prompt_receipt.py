"""Read-only projection of an existing task. Never dispatch or infer agent work."""

import hashlib


def prompt_receipt(task):
    args = task["args"]
    result = task.get("result") or {}
    evidence = task.get("evidence") or {}
    observed = evidence.get("last_observation") or evidence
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
