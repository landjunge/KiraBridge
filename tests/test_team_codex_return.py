"""One-shot returns to a session-bound coordinator, with isolated transports."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from test_codex_interim import setup_input
from test_team_coordinator_roles import TEAM, record, setup_team
from test_team_manager import domain as domain_fixture
from test_team_manager import message
from test_team_native_message_ping import FakeNativeHost

from kirabridge.bridge_core.config import NativeCodexBinding, VisibleTerminalBinding
from kirabridge.session_identity import issue

domain = domain_fixture
THREAD = "11111111-1111-7111-8111-111111111111"


def configure(team, tmp_path, visible=False):
    setup_team(team, coordinator="codex")
    bridge = team.bridge
    dispatcher = bridge.team_dispatcher
    dispatcher.teams = team
    dispatcher.workers = [asyncio.current_task()]
    cfg = team.config
    cfg.visible_handoffs.enabled = True
    cfg.session_input_policy.enabled = False
    for name in ("local", "codex"):
        policy = cfg.principals[name]
        policy.capabilities = sorted(
            set(policy.capabilities)
            | {
                "message.read",
                "message.send",
                "agent.execute",
                "session.input",
                "session.inspect",
                "terminal.execute",
            }
        )
        policy.message_peers = ["local" if name == "codex" else "codex"]
        policy.agents = ["codex"]
    worker = cfg.team.workers["codex"]
    if visible:
        worker.execution_scope = "existing_visible_terminal"
        cfg.visible_handoffs.bindings["codex"] = VisibleTerminalBinding(
            pane_id="terminal:202:ttys006",
            expected_pid=900,
            agent_pid=901,
            ready_pattern=r"^›\s*$",
        )
    else:
        worker.execution_scope = "existing_native_codex_root"
        cfg.visible_handoffs.native_codex = NativeCodexBinding(
            session_id=THREAD,
            thread_id=THREAD,
            source="cli",
            codex_home=str(tmp_path),
            host_executable=str(tmp_path / "codex"),
        )
    record(team, "codex", session=THREAD)
    assert team.coordinator_roles.codex_return_target(TEAM)
    return dispatcher


def ask(team):
    return team.send("codex", message(team_id=TEAM, recipient="local", idempotency_key="ask"))


def reply(team, original, **options):
    return team.send(
        "local",
        message(
            **{
                "team_id": TEAM,
                "recipient": "coordinator",
                "body": "Final result",
                "kind": "result",
                "reply_to": original["id"],
                "idempotency_key": "answer",
                **options,
            }
        ),
    )


def events(team, sent):
    return [
        (kind, json.loads(data))
        for kind, data in team.store.db.execute(
            "SELECT kind,metadata FROM team_events WHERE object_id=? ORDER BY seq", (sent["id"],)
        )
    ]


class Host(FakeNativeHost):
    async def prepare(self, binding):
        return {**await super().prepare(binding), "thread_cwd": self.cwd}

    async def deliver(self, binding, prepared, message_id, body, before_send):
        result = await super().deliver(binding, prepared, message_id, body, before_send)
        return {
            **result,
            "thread_id": THREAD,
            "session_id": THREAD,
            "accepted_at": 123,
            "turn_id": result["turn_id"] or "idle-start",
        }


@pytest.mark.parametrize("operation", ["turn/steer", "turn/start"])
async def test_exact_return_once(domain, tmp_path, operation, monkeypatch):
    dispatcher = configure(domain, tmp_path)
    monkeypatch.setattr(domain.bridge.agents, "budget_note", AsyncMock(return_value=None))
    host = Host(domain.config.visible_handoffs.native_codex, operation=operation)
    host.cwd = domain.config.team.workers["codex"].cwd
    dispatcher.codex_host = host
    original = ask(domain)
    sent = reply(domain, original)
    assert reply(domain, original)["id"] == sent["id"]
    await dispatcher.ping_worker
    assert len(host.deliveries) == 1, events(domain, sent)
    identifier, body, op = host.deliveries[0]
    assert (identifier, op) == (sent["id"], operation)
    assert body.endswith("Final result")
    kind, proof = events(domain, sent)[-1]
    assert kind == "team.message_native_ping_submitted" and proof["input_accepted"]
    assert not proof["recipient_confirmed"]
    assert domain._message(TEAM, sent["id"])["acknowledged"] is None
    assert reply(domain, original)["id"] == sent["id"]
    assert len(host.deliveries) == 1 and not domain.pending_native_pings()


@pytest.mark.parametrize("case", ["foreign", "old", "role", "loop"])
async def test_no_return_to_other_session_or_history(domain, tmp_path, case):
    dispatcher = configure(domain, tmp_path)
    original = ask(domain)
    options = {}
    if case == "foreign":
        options["recipient_session"] = issue(domain.store, "codex", "codex")[0]
    elif case == "old":
        domain.store.db.execute(
            "UPDATE team_events SET metadata='{}' WHERE object_id=?", (original["id"],)
        )
    elif case == "role":
        domain.config.visible_handoffs.native_codex.thread_id = (
            "22222222-2222-7222-8222-222222222222"
        )
    else:
        original = domain.send(
            "codex", message(team_id=TEAM, recipient="local", kind="answer", idempotency_key="loop")
        )
    sent = reply(domain, original, **options)
    assert dispatcher.ping_worker is None
    assert [kind for kind, _ in events(domain, sent)] == ["team.message_recorded"]


@pytest.mark.parametrize(
    "case", ["active", "idle", "draft", "foreign", "unconfirmed", "handoff", "disabled", "queue"]
)
async def test_manual_codex_return(domain, tmp_path, monkeypatch, case):
    dispatcher = configure(domain, tmp_path, visible=True)
    bridge = domain.bridge
    transport = {}
    await setup_input(bridge, transport, monkeypatch)
    if case == "idle":
        transport["text"] = transport["text"].split("\n\n", 1)[1]
        monkeypatch.setattr(bridge.agents, "budget_note", AsyncMock(return_value=None))
    if case == "queue":
        terminal = bridge.sessions.terminal_app
        insert = terminal.insert

        async def queue_hint(*args, **kwargs):
            await insert(*args, **kwargs)
            transport["text"] = transport["text"].replace(
                "← for agents · ? for shortcuts", "tab to queue message"
            )

        monkeypatch.setattr(terminal, "insert", queue_hint)
    if case == "draft":
        transport["text"] = transport["text"].replace("› ", "› unsent draft")
    if case == "disabled":
        bridge.config.visible_handoffs.allow_interim_messages = False
    observer = bridge.visible_handoffs.codex_reply

    async def prepare(binding, **kwargs):
        if case == "handoff" and transport["literal_calls"]:
            bridge.config.visible_handoffs.bindings["codex"].agent_pid += 1
        return {
            "state": "ready",
            "cursor": {
                "device": 1,
                "inode": 2,
                "process_identity": "exact",
                "thread_id": THREAD if case != "foreign" else "sibling",
            },
        }

    monkeypatch.setattr(observer, "prepare", prepare)
    receipt = (
        {"turn_id": "existing", "user_item_id": "exact"} if case in {"active", "idle"} else None
    )
    monkeypatch.setattr(observer, "input_receipt", AsyncMock(return_value=receipt))
    original = ask(domain)
    sent = reply(domain, original, kind="answer", recipient="codex")
    await dispatcher.ping_worker
    assert reply(domain, original, kind="answer", recipient="codex")["id"] == sent["id"]
    kind, proof = events(domain, sent)[-1]
    if case in {"handoff", "queue"}:
        assert [x[0] for x in transport["literal_calls"]] == ["paste"]
        assert kind == "team.message_native_ping_unknown"
        assert not proof["return_sent"]
    elif case in {"draft", "foreign", "disabled"}:
        assert not transport["literal_calls"]
        assert not proof.get("input_accepted")
    else:
        assert [x[0] for x in transport["literal_calls"]] == ["paste", "return"], events(
            domain, sent
        )
        assert transport["literal_calls"][0][1].endswith(sent["body"])
        assert proof["input_accepted"] is (True if receipt else None)
        assert kind == (
            "team.message_native_ping_submitted" if receipt else "team.message_native_ping_unknown"
        )
    assert domain._message(TEAM, sent["id"])["acknowledged"] is None


@pytest.mark.parametrize(
    "case", ["missing_receipt", "changed_turn", "uncertain", "no_grant", "different_origin"]
)
async def test_unproven_return_never_confirms_or_retries(domain, tmp_path, case):
    dispatcher = configure(domain, tmp_path)

    class Unconfirmed(Host):
        async def deliver(self, *args):
            result = await super().deliver(*args)
            if case == "changed_turn":
                result["turn_id"] = "other"
            else:
                result.pop("accepted_at")
            return result

    host = Unconfirmed(domain.config.visible_handoffs.native_codex, uncertain=case == "uncertain")
    host.cwd = domain.config.team.workers["codex"].cwd
    dispatcher.codex_host = host
    original = ask(domain)
    if case == "no_grant":
        domain.config.principals["local"].capabilities.remove("session.input")
    if case == "different_origin":
        domain.config.visible_handoffs.native_codex.source = "vscode"
    sent = reply(domain, original)
    if dispatcher.ping_worker:
        await dispatcher.ping_worker
    assert reply(domain, original)["id"] == sent["id"]
    assert len(host.deliveries) == (0 if case in {"no_grant", "different_origin"} else 1)
    assert not any(meta.get("input_accepted") for _, meta in events(domain, sent))
    assert domain._message(TEAM, sent["id"])["acknowledged"] is None
