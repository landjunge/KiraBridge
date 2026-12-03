import json
from datetime import datetime, timezone

import pytest

from kirabridge.bridge_core.models import BridgeError
from kirabridge.workplan_grok import (
    GrokWorkplanBinding,
    GrokWorkplanHooks,
    hook_payload,
    transcript_tip_matches,
)

SESSION = "01a23c76-f742-7fb3-9003-0803ea79a960"
PROMPT = "96e9e369-6a15-47ce-a1f6-f8bdae5332c7"
FINAL = "Synthetic Workplan validation Ω.\n\nAuftrag nicht abgearbeitet"


@pytest.fixture
def native_turn(tmp_path):
    transcript = tmp_path / SESSION / "updates.jsonl"
    transcript.parent.mkdir()
    binding = GrokWorkplanBinding(
        principal="operator",
        host_session="grok#2",
        native_session=SESSION,
        cwd=str(tmp_path),
        transcript_path=str(transcript),
        executable=str(tmp_path / "grok"),
        pane_id="terminal:1:ttys002",
        expected_pid=2,
        agent_pid=3,
        generation="a" * 64,
        model="synthetic-local",
        whiteboard_id="board",
        threaddesk_workspace=str(tmp_path),
        threaddesk_workspace_id="ws-" + "0" * 32,
    )
    hooks = GrokWorkplanHooks()
    hooks.enabled = True

    def event(name, at, **fields):
        return {
            "hookEventName": name,
            "sessionId": SESSION,
            "cwd": str(tmp_path),
            "workspaceRoot": str(tmp_path),
            "transcriptPath": str(transcript),
            "timestamp": datetime.fromtimestamp(at, timezone.utc).isoformat(),
            **fields,
        }

    def row(sequence, at, kind, prompt_id=None, **fields):
        return {
            "timestamp_us": int(at * 1_000_000),
            "params": {
                "sessionId": SESSION,
                "_meta": {
                    "eventId": f"{SESSION}-{sequence}",
                    **({"promptId": prompt_id, "chunkId": sequence} if prompt_id else {}),
                },
                "update": {"sessionUpdate": kind, **fields},
            },
        }

    rows = [
        row(3, 100.1, "hook_execution", event_name="user_prompt_submit", prompt_id=PROMPT),
        row(4, 100.2, "user_message_chunk", _meta={"modelId": "synthetic-local"}),
        row(6, 100.7, "agent_message_chunk", PROMPT, content={"type": "text", "text": FINAL}),
        row(9, 101.1, "hook_execution", event_name="stop", prompt_id=PROMPT),
        row(10, 102, "turn_completed", prompt_id=PROMPT, stop_reason="end_turn"),
    ]
    for item in (rows[0], rows[3], rows[4]):
        item["params"]["update"]["prompt_id"] = PROMPT

    def write():
        transcript.write_text("".join(json.dumps(item) + "\n" for item in rows))

    start = hook_payload(
        json.dumps(event("user_prompt_submit", 100, promptId=PROMPT, prompt="drop"))
    )
    stop = event(
        "stop",
        101,
        promptId=PROMPT,
        lastAssistantMessage=FINAL,
        stopHookActive=False,
        reason="end_turn",
        backgroundTasks=[],
        sessionCrons=[],
    )
    idle = event("notification", 162, notificationType="idle_prompt")
    return hooks, binding, rows, write, start, stop, idle


def test_native_idle_matches_only_current_successful_turn(native_turn):
    hooks, binding, rows, write, start, stop, idle = native_turn
    assert "prompt" not in start
    hooks.accept(binding, start, received_at=100)
    assert hooks.context(binding)["turn_id"] == PROMPT
    hooks.accept(binding, stop, received_at=101)
    with pytest.raises(BridgeError):
        hooks.context(binding)
    write()
    finished = hooks.accept(binding, idle, received_at=162)
    assert finished.final_text == FINAL
    assert transcript_tip_matches(finished, 162)
    assert hooks.accept(binding, idle, received_at=163) is None
    with pytest.raises(BridgeError):
        hooks.accept(
            binding.model_copy(update={"native_session": "different"}), idle, received_at=163
        )


@pytest.mark.parametrize(
    "failure",
    ["wrong-prompt", "new-user", "duplicate-completion", "truncated-file", "failed", "wrong-model"],
)
def test_idle_refuses_stale_or_ambiguous_transcript(native_turn, failure):
    hooks, binding, rows, write, start, stop, idle = native_turn
    hooks.accept(binding, start, received_at=100)
    hooks.accept(binding, stop, received_at=101)
    if failure == "wrong-prompt":
        rows[2]["params"]["_meta"]["promptId"] = "other"
    elif failure == "new-user":
        newer = json.loads(json.dumps(rows[0]))
        newer["params"]["_meta"]["eventId"] = f"{SESSION}-11"
        newer["params"]["update"]["prompt_id"] = "other"
        rows.append(newer)
    elif failure == "duplicate-completion":
        rows.append(rows[-1])
    elif failure == "failed":
        rows[-1]["params"]["update"]["stop_reason"] = "cancelled"
    elif failure == "wrong-model":
        rows[1]["params"]["update"]["_meta"]["modelId"] = "other"
    write()
    if failure == "truncated-file":
        with open(binding.transcript_path, "ab") as transcript:
            transcript.write(b'{"params":')
    assert hooks.accept(binding, idle, received_at=162) is None


@pytest.mark.parametrize("failure", ["blocked-stop", "cancelled", "truncated", "other-idle"])
def test_unconfirmed_events_do_not_finish(native_turn, failure):
    hooks, binding, _, write, start, stop, idle = native_turn
    hooks.accept(binding, start, received_at=100)
    if failure == "blocked-stop":
        stop["stopHookActive"] = True
    elif failure == "cancelled":
        stop["hookEventName"] = "stop_cancelled"
    elif failure == "truncated":
        stop["lastAssistantMessage"] += "… [+43 chars]"
    elif failure == "other-idle":
        idle["promptId"] = "unknown"
    hooks.accept(binding, stop, received_at=101)
    write()
    assert hooks.accept(binding, idle, received_at=162) is None


def test_duplicate_stop_invalidates_candidate(native_turn):
    hooks, binding, _, write, start, stop, idle = native_turn
    hooks.accept(binding, start, received_at=100)
    hooks.accept(binding, stop, received_at=101)
    hooks.accept(binding, stop, received_at=102)
    write()
    assert hooks.accept(binding, idle, received_at=162) is None


def test_standalone_visible_profiles_round_trip(native_turn, tmp_path):
    from kirabridge.bridge_core.config import Config
    from kirabridge.workplan_opencode_service import OpenCodeWorkplanScope

    _, grok, *_ = native_turn
    workdir = str(tmp_path)
    opencode = OpenCodeWorkplanScope(
        principal="operator",
        host_session="opencode#1",
        native_session="ses_fixture",
        workspace=workdir,
        profile="private",
        backend_pid=10,
        backend_generation="a" * 64,
        tui_generation="b" * 64,
        tui_scope=str(tmp_path / "scope.json"),
        whiteboard_id="board",
        threaddesk_workspace=workdir,
        threaddesk_workspace_id="ws-" + "0" * 32,
    )
    for name, profile in (("grok", grok), ("opencode", opencode)):
        original = Config.model_validate({"workplan_loop": {name: profile.model_dump()}})
        serialized = original.model_dump()
        assert serialized["workplan_loop"][name] == profile.model_dump()
        assert getattr(Config.model_validate(serialized).workplan_loop, name) == profile
