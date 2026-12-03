import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.workplan_claude import (
    NATIVE_VERSION,
    hook_payload,
    matches_binding,
    matches_idle,
    stop_text,
    transcript_tip_matches,
)

SESSION = str(UUID(int=1))
PROMPT = str(UUID(int=2))
FINAL = "Kurzer Stand\nAuftrag nicht abgearbeitet"


@pytest.fixture
def turn_fixture(tmp_path):
    cwd = str(tmp_path.resolve())
    binding = SimpleNamespace(
        native_session=SESSION,
        cwd=cwd,
        transcript_path=f"{cwd}/{SESSION}.jsonl",
        model="claude-sonnet-5-5",
    )
    turn = SimpleNamespace(
        binding=binding, prompt_id=PROMPT, final_text=FINAL, accepted_at=1000, enabled_at=999
    )
    records = [
        {
            "type": "user",
            "promptId": PROMPT,
            "turnPromptId": PROMPT,
            "message": {"role": "user"},
        },
        {"type": "attachment"},
        {
            "type": "assistant",
            "requestedModel": binding.model,
            "perTurnEffort": "low",
            "madeBy": "model",
            "message": {
                "role": "assistant",
                "model": binding.model,
                "stop_reason": "end_turn",
                "content": [{"type": "text", "text": FINAL}],
            },
        },
        {"type": "attachment"},
        {"type": "system", "subtype": "stop_hook_summary", "preventedContinuation": False},
        {"type": "system", "subtype": "turn_duration"},
    ]
    for i, record in enumerate(records, 10):
        record.update(
            cwd=cwd,
            sessionId=SESSION,
            isSidechain=False,
            version=NATIVE_VERSION,
            uuid=str(UUID(int=i)),
            parentUuid=str(UUID(int=i - 1)),
            timestamp=datetime.fromtimestamp(1000 + i, tz=timezone.utc).isoformat(),
        )
    event = {
        "cwd": cwd,
        "session_id": SESSION,
        "transcript_path": binding.transcript_path,
        "prompt_id": PROMPT,
    }

    def write():
        path = tmp_path / f"{SESSION}.jsonl"
        path.write_text("".join(json.dumps(record) + "\n" for record in records))
        path.chmod(0o600)
        return path

    return turn, event, records, write


def test_native_session_stop_and_idle_share_exact_prompt(turn_fixture):
    turn, event, _, _ = turn_fixture
    raw = json.dumps({**event, "hook_event_name": "UserPromptSubmit", "prompt": "not forwarded"})
    assert hook_payload(raw) == {**event, "hook_event_name": "UserPromptSubmit"}
    assert matches_binding(turn.binding, event)
    assert not matches_binding(turn.binding, {**event, "agent_id": "subagent"})
    stop = {
        **event,
        "hook_event_name": "Stop",
        "stop_hook_active": False,
        "last_assistant_message": FINAL,
        "effort": {"level": "low"},
    }
    assert stop_text(stop) == FINAL
    assert stop_text({**stop, "stop_hook_active": True}) is None
    assert stop_text({**stop, "effort": {"level": "medium"}}) is None
    idle = {**event, "hook_event_name": "Notification", "notification_type": "idle_prompt"}
    assert matches_idle(turn, idle)
    assert not matches_idle(turn, {**idle, "prompt_id": SESSION})
    assert not matches_idle(turn, {**idle, "prompt_id": None})
    assert not matches_idle(turn, {**idle, "notification_type": "permission_prompt"})
    with pytest.raises(BridgeError):
        hook_payload(json.dumps({**event, "hook_event_name": "SubagentStop"}))


def test_native_latest_root_text_and_completed_turn(turn_fixture):
    turn, _, records, write = turn_fixture
    records.insert(0, {"type": "mode", "sessionId": SESSION})
    records.append({"type": "last-prompt", "sessionId": SESSION})
    write()
    assert transcript_tip_matches(turn, 1075)
    assert not transcript_tip_matches(turn, 1200)


def test_native_start_clock_can_precede_hook_relay_but_not_runtime_enablement(turn_fixture):
    turn, _, _, write = turn_fixture
    turn.accepted_at = 1011
    write()
    assert transcript_tip_matches(turn, 1075)
    turn.enabled_at = 1011
    assert not transcript_tip_matches(turn, 1075)


def test_native_tool_result_can_share_prompt_id_without_replacing_root(turn_fixture):
    turn, _, records, write = turn_fixture
    initial, attachment, final = records[:3]
    tool_use = {
        **final,
        "uuid": str(UUID(int=20)),
        "parentUuid": initial["uuid"],
        "message": {"stop_reason": "tool_use"},
    }
    tool_result = {
        **initial,
        "uuid": str(UUID(int=21)),
        "parentUuid": tool_use["uuid"],
        "toolUseResult": {"isolated": True},
        "sourceToolAssistantUUID": tool_use["uuid"],
    }
    tool_result.pop("turnPromptId")
    attachment["parentUuid"] = tool_result["uuid"]
    records[1:1] = [tool_use, tool_result]
    write()
    assert transcript_tip_matches(turn, 1075)
    tool_result["sourceToolAssistantUUID"] = initial["uuid"]
    write()
    assert not transcript_tip_matches(turn, 1075)


@pytest.mark.parametrize(
    "problem",
    [
        "late_prompt",
        "model",
        "effort",
        "hook_block",
        "tip",
        "wrong_root",
        "wrong_version",
        "text",
        "not_final",
        "broken_ancestry",
        "untrusted_path",
        "changed_clock",
    ],
)
def test_wrong_or_ambiguous_completion_fails_closed(turn_fixture, problem):
    turn, _, records, write = turn_fixture
    if problem == "late_prompt":
        records.append({**records[0], "uuid": str(UUID(int=20)), "promptId": SESSION})
    elif problem == "model":
        records[2]["message"]["model"] = "claude-opus-4"
    elif problem == "effort":
        records[2]["perTurnEffort"] = "high"
    elif problem == "hook_block":
        records[-2]["preventedContinuation"] = True
    elif problem == "tip":
        records[-1]["subtype"] = "api_error"
    elif problem == "wrong_root":
        records[0]["turnPromptId"] = SESSION
    elif problem == "wrong_version":
        records[2]["version"] = "2.1.334"
    elif problem == "text":
        records[2]["message"]["content"][0]["text"] += " "
    elif problem == "not_final":
        records[2]["message"]["stop_reason"] = "tool_use"
    elif problem == "broken_ancestry":
        records[3]["parentUuid"] = str(UUID(int=40))
    elif problem == "changed_clock":
        turn.accepted_at = 1016
    path = write()
    if problem == "untrusted_path":
        path.chmod(0o666)
    assert not transcript_tip_matches(turn, 1075)
