import sqlite3
import time
import uuid
from types import SimpleNamespace

import pytest
from conftest import request

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.models import BridgeError, State, canonical, digest
from kirabridge.message_manager import MessageSend


@pytest.fixture
def voices(config):
    names = ["grok_app", "chatgpt", "grok", "codex", "local"]
    for name in names:
        policy = config.principals["local"].model_copy(deep=True)
        policy.approval_mode = "automatic"
        policy.capabilities += ["message.read", "message.send", "message.ack", "session.inspect"]
        policy.message_peers = [other for other in names if other != name]
        config.principals[name] = policy
    instance = Bridge(config)
    yield instance
    instance.store.close()


def message(recipient="codex", body="Daniels Diktat", key="one", **kwargs):
    return MessageSend(
        recipient=recipient,
        body=body,
        conversation_id="outgoing",
        idempotency_key=key,
        dispatch=False,
        request_reply=False,
        **kwargs,
    )


def legacy_buffer(bridge, sender, value, target=None):
    """Seed the immutable pre-upgrade record; new code must never stage it."""
    value = bridge.messages.voice_channel.route(sender, value)
    identifier = str(uuid.uuid4())
    now = time.time()
    payload = {
        **value.model_copy(update={"message_id": identifier}).model_dump(),
        "_transport": "message",
    }
    with bridge.store.transaction():
        bridge.store.db.execute(
            "INSERT INTO voice_message_buffers VALUES(?,?,?,?,?,?,'waiting',?,?,NULL)",
            (
                identifier,
                sender,
                value.idempotency_key,
                digest({"transport": "message", **value.model_dump()}),
                canonical(payload),
                target,
                now,
                now + bridge.config.voice_messaging.timeout_seconds,
            ),
        )
    return bridge.messages.get(sender, identifier)


@pytest.mark.parametrize("sender", ["grok_app", "chatgpt", "codex", "grok"])
def test_non_dispatch_requests_only_record_history_for_all_four_senders(voices, sender):
    recipient = "grok" if sender == "codex" else "codex"
    value = message(recipient)
    sent = voices.messages.send(sender, value)
    assert sent["body"] == value.body and "message_buffer" not in sent
    assert voices.messages.send(sender, value)["id"] == sent["id"]
    history = voices.messages.conversation(recipient, sent["conversation_id"])["messages"]
    assert [row["id"] for row in history] == [sent["id"]]
    assert history[0]["body"] == value.body
    assert history[0]["receipt"] is None and history[0]["acknowledged"] is None
    assert not voices.messages.receive(recipient)["messages"]
    assert not voices.messages.voice_channel.profile(sender)["voice_message_gate"]
    assert voices.store.db.execute("SELECT count(*) FROM voice_message_buffers").fetchone()[0] == 0
    with pytest.raises(BridgeError):
        voices.messages.send(sender, value.model_copy(update={"body": "changed"}))


@pytest.mark.parametrize("sender", ["grok", "codex"])
def test_terminal_history_is_literal_without_redelivery(voices, sender):
    recipient = "codex" if sender == "grok" else "grok"
    for i, body in enumerate(["hello", "literal go-go-go"]):
        sent = voices.messages.send(sender, message(recipient, body, str(i)))
        assert sent["body"] == body
        assert "message_buffer" not in sent
    history = voices.messages.conversation(recipient, sent["conversation_id"])["messages"]
    assert [row["body"] for row in history] == ["hello", "literal go-go-go"]
    assert all(row["receipt"] is None and row["acknowledged"] is None for row in history)
    assert not voices.messages.receive(recipient)["messages"]


def test_old_marker_is_literal_and_never_a_new_approval_requirement(voices):
    value = message(body="Wörtliches Diktat.\ngo-go-go\n")
    sent = voices.messages.send("grok_app", value)
    assert sent["body"] == value.body
    assert voices.messages.send("grok_app", value)["id"] == sent["id"]


def test_timeout_survives_restart_and_does_not_append_or_dispatch(voices, config, monkeypatch):
    config.voice_messaging.timeout_seconds = 7
    pending = legacy_buffer(voices, "grok_app", message("chatgpt"))
    reopened = Bridge(config)
    try:
        assert (
            reopened.messages.get("grok_app", pending["id"])["message_buffer"]
            == pending["message_buffer"]
        )
        import kirabridge.voice_message_policy as module

        monkeypatch.setattr(
            module, "time", SimpleNamespace(time=lambda: pending["message_buffer"]["expires"] + 1)
        )
        with pytest.raises(BridgeError, match="Buffers are off"):
            reopened.messages.voice_policy.release("grok_app", pending["id"], "go-go-go")
        expired = reopened.messages.send("grok_app", message("chatgpt"))
        assert expired["message_buffer"]["state"] == "expired"
        assert not reopened.messages.conversation("local", "eve-kira-shared")["messages"]
        assert not reopened.messages.receive("chatgpt")["messages"]
    finally:
        reopened.store.close()


def test_pending_release_is_refused_because_queues_are_off(voices):
    pending = legacy_buffer(voices, "grok_app", message("chatgpt"))
    newer = voices.messages.send("grok_app", message("chatgpt", "neu go-go-go", "new"))
    # Queues are off: a buffered message is never delivered later.
    with pytest.raises(BridgeError, match="Buffers are off"):
        voices.messages.voice_policy.release("grok_app", pending["id"], "go-go-go")
    assert not voices.messages.receive("chatgpt", after=newer["seq"])["messages"]


def test_shared_channel_has_three_members_and_permanent_paginated_log(voices, config):
    config.messaging.max_conversation_messages = 2
    channel = voices.messages
    for i in range(5):
        sender, recipient = ("grok_app", "chatgpt") if i % 2 == 0 else ("chatgpt", "grok_app")
        sent = channel.send(sender, message(recipient, f"Diktat {i} go-go-go", str(i)))
        assert sent["conversation_id"] == "eve-kira-shared"
        assert sent["position"] == i + 1
        assert sent["created"] <= time.time()
    first = channel.conversation("local", "eve-kira-shared", limit=2)
    assert set(first["participants"]) == {"local", "grok_app", "chatgpt"}
    assert first["append_only"]
    next_page = channel.conversation("local", "eve-kira-shared", first["next_cursor"])
    assert len(next_page["messages"]) == 3
    selected = first["messages"][0]
    for principal in ["codex", "grok"]:
        for action in [
            lambda principal=principal: channel.conversation(principal, "eve-kira-shared"),
            lambda principal=principal: channel.get(principal, selected["id"]),
            lambda principal=principal: channel.events(principal, selected["id"]),
            lambda principal=principal: channel.receive(
                principal, conversation_id="eve-kira-shared"
            ),
            lambda principal=principal: channel.send(
                principal,
                message("chatgpt").model_copy(update={"conversation_id": "eve-kira-shared"}),
            ),
        ]:
            with pytest.raises(BridgeError):
                action()
        assert not channel.receive(principal)["messages"]
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        voices.store.db.execute("DELETE FROM messages WHERE id=?", (selected["id"],))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        voices.store.db.execute("UPDATE messages SET body='changed' WHERE id=?", (selected["id"],))
    assert not channel.receive("chatgpt")["messages"]
    received = channel.get("chatgpt", selected["id"])
    assert received["recipient"] == "chatgpt" and received["receipt"] is None
    with pytest.raises(BridgeError) as denied:
        channel.ack("chatgpt", received["id"], "no-issued-receipt")
    assert denied.value.code == "receipt_conflict"
    assert channel.get("chatgpt", selected["id"])["acknowledged"] is None
    # Only an authorized observer, not the history reader, can now confirm receipt.
    from receiver_fixtures import observe_addressed

    observe_addressed(voices, "chatgpt", selected["id"])
    assert len(channel.conversation("local", "eve-kira-shared")["messages"]) == 5


async def test_eve_session_input_standing_grant_bypasses_gate_and_manual_approval(
    voices,
    config,
    monkeypatch,
):
    config.session_input_policy.enabled = True
    policy = config.principals["grok_app"]
    policy.approval_mode = "manual"
    policy.permission_level = "ask"
    policy.automatic_operations = ["session.input"]
    calls = []

    async def selected(principal, pane_id, expected_pid):
        # The real selector returns a current session row or raises.
        return {
            "pane_id": pane_id,
            "expected_pid": expected_pid,
            "transport": "tmux",
            "processes": [],
            "busy": False,
        }

    async def command(*args, **kwargs):
        calls.append(args)
        return ""

    monkeypatch.setattr(voices.sessions, "selected", selected)
    monkeypatch.setattr(voices.sessions.tmux, "command", command)
    value = request("session.input", {"pane_id": "%1", "expected_pid": 1, "text": "Diktat"})
    queued = voices.prepare("grok_app", value)
    assert queued["state"] == State.QUEUED
    assert "input_buffer" not in queued
    await voices.tasks.start()
    try:
        assert (await voices.tasks.wait("grok_app", value.task_id, 5))["state"] == State.COMPLETED
        assert calls[0][5] == "Diktat"
        assert voices.prepare("grok_app", value)["state"] == State.COMPLETED
        assert len(calls) == 1
    finally:
        await voices.tasks.stop()
    other = voices.prepare(
        "grok_app", request("file.list", {"path": policy.roots[0]}, task_id="ask")
    )
    assert other["state"] == State.CREATED


def test_terminal_session_input_is_outside_voice_buffer_policy(voices, config):
    config.session_input_policy.enabled = True
    for sender in ["codex", "grok"]:
        queued = voices.prepare(
            sender,
            request(
                "session.input",
                {
                    "pane_id": "%1",
                    "expected_pid": 1,
                    "text": "hello",
                },
                task_id=sender,
            ),
        )
        assert queued["state"] == State.QUEUED
        assert "input_buffer" not in queued


def test_team_messages_need_no_special_token_and_voice_pair_uses_private_log(voices, config):
    from kirabridge.bridge_core.config import TeamConfig, TeamWorkerConfig
    from kirabridge.team_manager.models import TeamCreate, TeamMessageSend

    names = ["grok_app", "chatgpt", "codex", "local"]
    config.team = TeamConfig(enabled=True, workers={name: TeamWorkerConfig() for name in names})
    for name in names:
        config.principals[name].capabilities += ["team.manage", "team.read", "team.write"]
    teams = voices.teams
    teams.create(
        "local",
        TeamCreate(
            team_id="voice-team",
            name="Voice team",
            coordinator="local",
            members={name: "worker" for name in names if name != "local"},
            idempotency_key="create",
        ),
    )
    value = TeamMessageSend(
        team_id="voice-team", recipient="codex", body="Diktat", idempotency_key="team-dictation"
    )
    sent = teams.send("grok_app", value)
    assert sent["body"] == "Diktat"
    assert "message_buffer" not in sent
    assert teams.send("grok_app", value)["id"] == sent["id"]
    marked = value.model_copy(update={"body": "Noch eins go-go-go", "idempotency_key": "marked"})
    assert teams.send("grok_app", marked)["body"] == "Noch eins go-go-go"
    assert teams.send("grok_app", marked)["body"] == "Noch eins go-go-go"
    pair = value.model_copy(
        update={"recipient": "chatgpt", "body": "Privat go-go-go", "idempotency_key": "private"}
    )
    private = teams.send("grok_app", pair)
    assert private["conversation_id"] == "eve-kira-shared"
    assert len(teams.messages("codex", "voice-team")["messages"]) == 2
    with pytest.raises(BridgeError):
        voices.messages.get("codex", private["id"])


def test_release_never_delivers_and_keeps_original_waiting_buffer(voices, config):
    held = legacy_buffer(voices, "grok_app", message())
    config.principals["codex"].message_peers = []
    with pytest.raises(BridgeError):
        voices.messages.voice_policy.release("grok_app", held["id"], "go-go-go")
    assert voices.messages.get("grok_app", held["id"])["message_buffer"]["state"] == "waiting"
    assert voices.store.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0
    config.principals["codex"].message_peers = ["grok_app"]
    with pytest.raises(BridgeError, match="Buffers are off"):
        voices.messages.voice_policy.release("grok_app", held["id"], "go-go-go")
    assert voices.store.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 0


@pytest.mark.parametrize("sender", ["chatgpt", "grok_app"])
def test_old_waiting_buffer_does_not_send_on_retry_or_reopen(voices, config, sender):
    value = message()
    held = legacy_buffer(voices, sender, value)
    reopened = Bridge(config)
    try:
        retry = reopened.messages.send(sender, value)
        assert retry["id"] == held["id"]
        assert retry["message_buffer"]["state"] == "waiting"
        assert not reopened.messages.receive("codex")["messages"]
    finally:
        reopened.store.close()


def test_updates_cannot_enable_the_retired_voice_gate(config):
    from pydantic import ValidationError

    from kirabridge.bridge_core.config import VoiceMessagingConfig

    assert not VoiceMessagingConfig().release_required
    with pytest.raises(ValidationError):
        VoiceMessagingConfig(release_required=True)


def test_missing_message_permission_still_blocks_voice_requests(voices, config):
    config.principals["chatgpt"].capabilities.remove("message.send")
    with pytest.raises(BridgeError) as exc:
        voices.messages.send("chatgpt", message())
    assert exc.value.code == "forbidden"
