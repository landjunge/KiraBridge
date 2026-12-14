"""Real authenticated HTTP distinguishes busy native admission from inbox guidance.

The terminal boundary is simulated; no operator terminal, live inbox or token is used.
"""
# Imported fixtures are used by pytest.
# ruff: noqa: F811

import json

import pytest
from test_mcp import http_bridge  # noqa: F401
from test_visible_handoff import visible  # noqa: F401

from kirabridge.bridge_core.config import ReceiverConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.message_manager import MessageSend


@pytest.fixture
def working_channel(visible, monkeypatch):
    bridge, transport = visible
    for name in ("chatgpt", "codex", "foreign"):
        if name == "foreign":
            bridge.config.principals[name] = bridge.config.principals["codex"].model_copy(deep=True)
        policy = bridge.config.principals[name]
        policy.token_env = "TEST_WORKING_CHANNEL_" + name.upper()
        monkeypatch.setenv(policy.token_env, name + "-working-" + "x" * 40)
    bridge.config.messaging.receivers["codex"] = ReceiverConfig(
        cwd=bridge.config.principals["codex"].roots[0], timeout=3
    )
    admissions = []

    async def working(*args):
        admissions.append(args)
        error = BridgeError("visible_target_working", "Codex is already working")
        error.observation = {
            "state": "working",
            "ready": False,
            "reason": "current_progress_row",
            "input_empty": True,
            "target": "codex",
        }
        raise error

    async def no_execution(*args, **kwargs):
        pytest.fail("Working-session guidance must not launch an agent execution")

    monkeypatch.setattr(bridge.visible_handoffs, "dispatch_ready", working)
    monkeypatch.setattr(bridge.agents, "execute", no_execution)
    return bridge, transport, admissions


async def connect(clients, endpoint):
    for name in ("chatgpt", "codex", "foreign"):
        await clients.connect(Peer(name, url=endpoint, token=name + "-working-" + "x" * 40))


async def call(clients, name, tool, arguments):
    return (await clients.call(name, tool, arguments)).structuredContent


def message(key, *, kind="note", conversation="ongoing-guidance"):
    return {
        "recipient": "codex",
        "conversation_id": conversation,
        "idempotency_key": key,
        "body": "Apply this additional whiteboard instruction at the next checkpoint.",
        "kind": kind,
        "dispatch": False,
        "request_reply": False,
    }


@pytest.mark.parametrize(
    "state,evidence,route",
    [
        ("failed", {}, "managed_receiver"),
        ("failed", {"phase": "managed_receiver"}, "managed_receiver"),
        ("blocked", {"phase": "direct_admission"}, "failed_visible_admission"),
        ("unknown", {"phase": "direct_admission"}, "managed_receiver"),
        ("completed", {"phase": "direct_admission"}, "managed_receiver"),
        ("queued", {"phase": "direct_admission"}, "history_only"),
        (
            "failed",
            {"phase": "direct_admission", "session_scope": "existing_visible_terminal"},
            "existing_visible_terminal",
        ),
    ],
)
def test_route_annotation_uses_persisted_failure_without_changing_history(
    working_channel, state, evidence, route
):
    bridge, _, _ = working_channel
    sent = bridge.messages.send("chatgpt", MessageSend(**message("route-evidence")))
    bridge.store.db.execute(
        "INSERT INTO message_jobs(message_id,state,evidence) VALUES(?,?,?)",
        (sent["id"], state, json.dumps(evidence)),
    )
    before = list(bridge.store.db.iterdump())
    result = bridge.messages.get("chatgpt", sent["id"])
    assert result["processing_route"] == route
    assert result["processing"]["state"] == state
    assert result["processing"]["evidence"] == evidence
    assert list(bridge.store.db.iterdump()) == before


async def test_explicit_note_is_history_without_delivery_or_replay(working_channel, http_bridge):
    bridge, transport, admissions = working_channel
    _, endpoint = http_bridge
    request = message("new-checkpoint-guidance")
    async with MCPClientPool() as clients:
        await connect(clients, endpoint)
        sent = await call(clients, "chatgpt", "message_send", {"message": request})
        unrelated = await call(
            clients,
            "chatgpt",
            "message_send",
            {"message": message("other-channel", conversation="other-channel")},
        )
        assert sent["processing"] is None
        assert sent["processing_route"] == "history_only"
        assert sent["delivered"] is sent["acknowledged"] is None
        assert admissions == [] and transport["calls"] == []
        assert bridge.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 0
        assert bridge.store.db.execute("SELECT count(*) FROM queue_holds").fetchone()[0] == 0
        assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0

        arguments = {"conversation_id": request["conversation_id"], "after": 0}
        received = await call(clients, "codex", "message_receive", arguments)
        assert not received["messages"]
        retry = await call(clients, "chatgpt", "message_send", {"message": request})
        assert retry["id"] == sent["id"] and retry["receipt"] is None
        for item in (sent, unrelated):
            history = await call(clients, "codex", "message_get", {"message_id": item["id"]})
            assert history["delivered"] is history["acknowledged"] is None
            assert history["body"] == item["body"]
        for actor in ("chatgpt", "foreign", "codex"):
            denied = await call(
                clients, actor, "message_ack", {"message_id": sent["id"], "receipt": "foreign"}
            )
            assert "error" in denied
        assert not (await call(clients, "codex", "message_receive", arguments))["messages"]
        assert not admissions and not transport["calls"]
        assert not bridge.store.db.execute(
            "SELECT 1 FROM message_events WHERE kind IN "
            "('message.acknowledged','message.delivered')"
        ).fetchone()
