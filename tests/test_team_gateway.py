"""Real authenticated team tools and CLI use the same domain and private boundaries."""

import asyncio
import json
import os
import subprocess
import sys

import pytest
from test_mcp import http_bridge as live_http_fixture

from kirabridge.bridge_core.config import PrincipalConfig, TeamConfig, TeamWorkerConfig
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.roles import RoleProfilesConfig
from kirabridge.session_identity import end, issue
from kirabridge.team_manager.models import TeamWorkCreate

http_bridge = live_http_fixture


async def setup_team(http_bridge, *, coordinator="local"):
    bridge, endpoint = http_bridge
    bridge.config.team = TeamConfig(
        enabled=True, workers={name: TeamWorkerConfig() for name in ("local", "other")}
    )
    for policy in bridge.config.principals.values():
        policy.capabilities += ["team.read", "team.write", "team.manage"]
        policy.approval_mode = "automatic"
    pool = MCPClientPool()
    await pool.__aenter__()
    await pool.connect(Peer("owner", url=endpoint, token="local-test-" + "a" * 40))
    await pool.connect(Peer("peer", url=endpoint, token="other-test-" + "b" * 40))
    response = await pool.call(
        "owner",
        "team_create",
        {
            "request": {
                "team_id": "gateway",
                "name": "Gateway team",
                "members": {"other": "worker"},
                "coordinator": coordinator,
                "idempotency_key": "create-gateway",
            }
        },
    )
    assert response.structuredContent["owner"] == "local"
    return bridge, endpoint, pool


async def test_scoped_api_alias_uses_authenticated_session_and_exact_key(http_bridge, monkeypatch):
    from pathlib import Path

    import httpx
    from test_openrouter_adapter import _config, _scoped_catalogue

    from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL

    bridge, endpoint = http_bridge
    adapter = bridge.agents.adapters["openrouter_api"]
    adapter.model_catalog_reader = _scoped_catalogue()
    root = bridge.config.principals["local"].roots[0]
    policy = bridge.config.principals["local"]
    policy.approval_mode = "automatic"
    policy.capabilities += ["agent.execute"]
    aliases = ("openrouter-test-a", "openrouter-test-b")
    policy.agents = list(aliases)
    expected = []
    for alias, suffix in zip(aliases, ("FIRST", "SECOND"), strict=True):
        env = f"OPENROUTER_API_KEY_{suffix}"
        key = f"synthetic-{suffix.lower()}-test"
        expected.append(f"Bearer {key}")
        monkeypatch.setenv(env, key)
        bridge.config.agents[alias] = _config(
            openrouter_credential_routes={
                OPENROUTER_DEFAULT_MODEL: {"sources": [{"reference": f"env:{env}"}]},
            }
        )
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-legacy-test")
    called = []

    def provider(request):
        called.append(request.headers["Authorization"])
        return httpx.Response(
            200,
            json={
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [{"message": {"content": "fixture reply"}, "finish_reason": "stop"}],
            },
        )

    monkeypatch.setattr(
        adapter,
        "client_factory",
        lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(provider), **kwargs),
    )
    session, key = issue(bridge.store, "local", "kiros")
    token = "local-test-" + "a" * 40
    async with MCPClientPool() as pool:
        await pool.connect(
            Peer("with-session", url=endpoint, token=token, session=f"{session}:{key}")
        )
        await pool.connect(Peer("principal-only", url=endpoint, token=token))

        async def submit(peer, alias, task_id):
            request = {
                "task_id": task_id,
                "idempotency_key": task_id,
                "operation": "agent.execute",
                "arguments": {
                    "agent": alias,
                    "prompt": "Fixture",
                    "cwd": str(Path(root)),
                    "timeout": 10,
                },
            }
            response = await pool.call(peer, "task_request", {"request": request})
            result = response.structuredContent
            assert result is not None, response.content
            for _ in range(10):
                if result.get("error") or result.get("state") in {
                    "completed",
                    "failed",
                    "unknown",
                    "rejected",
                    "blocked",
                }:
                    break
                await asyncio.sleep(0.1)
                result = (await pool.call(peer, "task_get", {"task_id": task_id})).structuredContent
            return result

        for i, alias in enumerate(aliases):
            result = await submit("with-session", alias, f"credential-route-{i}")
            assert result["state"] == "completed", (
                result.get("error"),
                result.get("result"),
                called,
            )
        denied = await submit("principal-only", aliases[0], "credential-no-session")
        assert denied["error"]["code"] == "credential_session_required"
        assert (
            bridge.store.db.execute(
                "SELECT 1 FROM tasks WHERE id=?", ("credential-no-session",)
            ).fetchone()
            is None
        )
        assert called == expected
        task_id = "credential-route-0"
        pause = asyncio.get_running_loop().create_future()
        adapter.budget_pauses[task_id] = ("exact-pause", pause)
        try:
            request = {"task_id": task_id, "pause_id": "exact-pause"}
            denied = await pool.call("principal-only", "task_resume_budget", request)
            assert denied.structuredContent["error"]["code"] == "credential_session_conflict"
            assert not pause.done()
            accepted = await pool.call("with-session", "task_resume_budget", request)
            assert accepted.structuredContent == {"id": task_id, "resumed": True}
            duplicate = await pool.call("with-session", "task_resume_budget", request)
            assert duplicate.structuredContent["error"]["code"] == "budget_pause_unavailable"
        finally:
            adapter.budget_pauses.pop(task_id, None)


async def test_worker_inbox_is_exact_and_ack_is_explicit_without_coordinator(http_bridge):
    from kirabridge.bridge_core.config import AgentConfig
    from kirabridge.kiros_workspace import claim_worker_turn, worker_inbox
    from kirabridge.session_identity import credential_path, write_file

    bridge, endpoint, pool = await setup_team(http_bridge, coordinator=None)
    bridge.config.agents["other"] = AgentConfig(kind="codex")
    sender_policy = bridge.config.principals["local"]
    worker_policy = bridge.config.principals["other"]
    sender_policy.capabilities += [
        "message.send",
        "agent.execute",
        "session.inspect",
        "session.input",
    ]
    worker_policy.capabilities += ["message.read", "agent.execute"]
    sender_policy.agents = worker_policy.agents = ["other"]
    sender_policy.message_peers = ["other"]
    worker_policy.message_peers = ["local"]
    target, key = issue(bridge.store, "other", "other")
    sibling, sibling_key = issue(bridge.store, "other", "other")
    write_file(credential_path(bridge.config.data_dir, target), target, key)
    write_file(credential_path(bridge.config.data_dir, sibling), sibling, sibling_key)
    request = {
        "team_id": "gateway",
        "recipient": "other",
        "recipient_session": target,
        "body": "direct probe",
        "kind": "note",
        "idempotency_key": "worker-inbox-probe",
    }
    try:
        sent = (
            await pool.call("owner", "team_message_send", {"request": request})
        ).structuredContent
        assert sent["recipient_session"] == target
        frame = await worker_inbox(bridge.config, "gateway", target)
        assert frame == {
            "session": target,
            "messages": [
                {
                    "id": sent["id"],
                    "body": "direct probe",
                    "sender": "local",
                    "acknowledged": False,
                    "fresh": True,
                }
            ],
        }
        assert await worker_inbox(bridge.config, "gateway", sibling) == {
            "session": sibling,
            "messages": [],
        }
        read = await pool.call(
            "peer", "team_messages", {"team_id": "gateway", "session_inbox": True}
        )
        assert read.structuredContent["error"]["code"] == "session_unauthorized"
        await pool.connect(
            Peer("worker", url=endpoint, token="other-test-" + "b" * 40, session=f"{target}:{key}")
        )
        nonce = "1" * 32
        assert sent["wake_state"] == "offered"
        assert not (await claim_worker_turn(bridge.config, "gateway", sibling, sent["id"], nonce))[
            "confirmed"
        ]
        sender_policy.message_peers = []
        assert not (await claim_worker_turn(bridge.config, "gateway", target, sent["id"], nonce))[
            "confirmed"
        ]
        sender_policy.message_peers = ["other"]
        assert (await claim_worker_turn(bridge.config, "gateway", target, sent["id"], nonce))[
            "confirmed"
        ]
        assert not (
            await claim_worker_turn(bridge.config, "gateway", target, sent["id"], "2" * 32)
        )["confirmed"]
        ack = await pool.call(
            "worker", "team_message_ack", {"team_id": "gateway", "message_id": sent["id"]}
        )
        assert ack.structuredContent["acknowledged"]
        row = (await worker_inbox(bridge.config, "gateway", target))["messages"][0]
        assert row["acknowledged"] and not row["fresh"]
    finally:
        await pool.__aexit__(None, None, None)


async def test_kiros_terminal_control_reuses_authenticated_session_operations(
    http_bridge, monkeypatch
):
    from types import SimpleNamespace
    from uuid import uuid4

    from test_cli_navigation_m1 import MODEL_MENU, REASONING_MENU

    from kirabridge import kiros_terminal

    bridge, _, pool = await setup_team(http_bridge, coordinator=None)
    policy = bridge.config.principals["local"]
    for capability in (
        "session.catalog",
        "session.inspect",
        "session.read",
        "session.input",
        "terminal.execute",
    ):
        if capability not in policy.capabilities:
            policy.capabilities.append(capability)

    policy.capabilities.append("agent.execute")
    policy.agents.append("codex")

    pid = 12345
    generation = "test:12345:123.000000"
    session = "codex#42"
    pane = f"kiros:{session}"
    requests = []
    screen = "visible output"
    workspace_id, member_id = str(uuid4()), str(uuid4())

    def client_request(asked_session, body):
        assert asked_session == session
        requests.append(body)
        identity = {key: body[key] for key in ("session", "generation", "expected_pid")}
        if body["action"] == "bridge.read":
            return {**identity, "text": screen, "next_cursor": "a" * 64}
        assert body["action"] == "bridge.input"
        key = body.get("key")
        return {
            **identity,
            "paste_event_sent": key is None,
            "return_sent": body["submit"],
            **({"navigation_key_sent": key} if key in {"up", "down"} else {}),
            **({"session_key_sent": True} if key == "session" else {}),
        }

    registry = SimpleNamespace(
        read_registry=lambda: [
            {
                "id": session,
                "pid": pid,
                "generation": generation,
                "bridge_session": session,
                "state": "running",
                "owner": "swift",
                "owner_confirmed": True,
                "cli": "codex",
                "team_id": workspace_id,
                "member_id": member_id,
            }
        ],
        client_request=client_request,
    )
    monkeypatch.setattr(kiros_terminal, "_registry", lambda: registry)
    monkeypatch.setattr(kiros_terminal, "_socket_available", lambda *_: True)
    monkeypatch.setattr(
        kiros_terminal,
        "process_generation",
        lambda actual: {"boot": "test", "birth": "123.000000"} if actual == pid else None,
    )
    try:
        catalog = await pool.call("owner", "session_catalog", {"transport": "kiros"})
        assert catalog.structuredContent["sessions"][0]["pane_id"] == pane
        read = await pool.call("owner", "session_read", {"pane_id": pane, "expected_pid": pid})
        assert read.structuredContent["text"] == "visible output"
        cursor = read.structuredContent["next_cursor"]
        assert len(cursor) == 64 and cursor != "a" * 64
        next_read = await pool.call(
            "owner", "session_read", {"pane_id": pane, "expected_pid": pid, "since": cursor}
        )
        assert next_read.structuredContent["follow"] == "unchanged"
        stale = await pool.call("owner", "session_read", {"pane_id": pane, "expected_pid": pid + 1})
        assert stale.structuredContent["error"]["code"] == "session_selection_changed"
        payload = {
            "task_id": "kiros-terminal-write",
            "idempotency_key": "kiros-terminal-write",
            "operation": "session.input",
            "arguments": {"pane_id": pane, "expected_pid": pid, "text": "one exact notice"},
        }
        queued = await pool.call("owner", "task_submit", {"request": payload})
        assert queued.structuredContent["id"] == payload["task_id"]
        await bridge.tasks.wait("local", payload["task_id"])
        observed = await pool.call("owner", "task_get", {"task_id": payload["task_id"]})
        assert observed.structuredContent["state"] == "completed", observed.structuredContent
        assert [r["action"] for r in requests] == ["bridge.read", "bridge.read", "bridge.input"]
        assert requests[-1]["text"] == "one exact notice"

        include_second_model = False

        async def priced_models(cli, config, *, workspace_id, member_id):
            assert cli == "codex" and str(workspace_id) == registry.read_registry()[0]["team_id"]
            assert str(member_id) == registry.read_registry()[0]["member_id"]
            labels = {"GPT-6.1-Sol": "priced-model"}
            pricing = {"priced-model": {"free": True, "input": "0", "output": "0"}}
            if include_second_model:
                labels["GPT-6-Astra"] = "other-priced-model"
                pricing["other-priced-model"] = {"free": False, "input": "2", "output": "4"}
            return {"native_model_labels": labels, "pricing": pricing}

        monkeypatch.setattr("kirabridge.kiros_workspace.member_models", priced_models)
        screen = "synthetic history omitted\n\n" + MODEL_MENU
        result = await pool.call(
            "owner",
            "kiros_codex_model_status",
            {"pane_id": pane, "expected_pid": pid},
        )
        selection_cursor = result.structuredContent.pop("selection_cursor")
        assert len(selection_cursor) == 64
        assert result.structuredContent == {
            "status": "observed",
            "session": session,
            "generation": generation,
            "current_model": "priced-model",
            "highlighted_row": 1,
            "choices": [
                {
                    "row": 1,
                    "model": "priced-model",
                    "pricing": {"free": True, "input": "0", "output": "0"},
                }
            ],
        }
        assert requests[-1]["action"] == "bridge.read"
        include_second_model = True
        compare = {
            "pane_id": pane,
            "expected_pid": pid,
            "expected_generation": generation,
            "expected_model": "other-priced-model",
        }
        screen = MODEL_MENU.replace("› 1.", "  1.").replace("  2.", "› 2.")
        highlighted = await pool.call("owner", "kiros_codex_model_status", compare)
        assert highlighted.structuredContent["current_model_matches"] is False
        screen = screen.replace("Sol (current)", "Sol").replace("Astra ", "Astra (current) ")
        current = await pool.call("owner", "kiros_codex_model_status", compare)
        assert current.structuredContent["current_model_matches"] is True
        assert current.structuredContent["current_model"] == "other-priced-model"

        async def submit_model(task_id, model, cursor, key="enter", effort=None):
            request = {
                "task_id": task_id,
                "idempotency_key": task_id,
                "operation": "session.input",
                "arguments": {
                    "pane_id": pane,
                    "expected_pid": pid,
                    "expected_agent_pid": pid,
                    "key": key,
                    "submit": key == "enter",
                    "intent": "codex_model",
                    "expected_cursor": cursor,
                    "expected_model": model,
                    **({"expected_effort": effort} if effort else {}),
                },
            }
            await pool.call("owner", "task_submit", {"request": request})
            await bridge.tasks.wait("local", task_id)
            value = await pool.call("owner", "task_get", {"task_id": task_id})
            return value.structuredContent

        before_confirm = len(requests)
        paid = await submit_model("model-paid", "other-priced-model", selection_cursor)
        assert paid["error"]["code"] == "model_unavailable"
        assert len(requests) == before_confirm
        selected = await submit_model("model-free", "priced-model", selection_cursor)
        assert selected["state"] == "completed", selected
        assert requests[-1]["model_label"] == "GPT-6.1-Sol" and requests[-1]["key"] == "enter"
        repeated = await submit_model("model-reused-cursor", "priced-model", selection_cursor)
        assert repeated["error"]["code"] == "visible_capture_unavailable"
        assert len(requests) == before_confirm + 1

        navigation = await submit_model(
            "model-move-up",
            "priced-model",
            current.structuredContent["selection_cursor"],
            "up",
        )
        assert navigation["state"] == "completed", navigation
        assert navigation["result"]["navigation_key_sent"] == "up"
        assert requests[-1]["model_label"] == "GPT-6.1-Sol"
        screen = REASONING_MENU
        reasoning = await pool.call("owner", "kiros_codex_model_status", compare)
        assert reasoning.structuredContent == {
            "status": "reasoning_selection_required",
            "session": session,
            "generation": generation,
            "pending_model": "other-priced-model",
        }
        screen = REASONING_MENU.replace("GPT-6-Astra", "GPT-6.1-Sol").replace(
            "enter select · esc back",
            "enter default · s session · esc back",
        )
        session_choice = await pool.call("owner", "kiros_codex_model_status", compare)
        cursor = session_choice.structuredContent.pop("selection_cursor")
        assert session_choice.structuredContent["session_effort"] == "medium"
        applied = await submit_model(
            "model-this-session", "priced-model", cursor, "session", "medium"
        )
        assert applied["state"] == "completed", applied
        assert applied["result"]["session_key_sent"] and not applied["result"]["return_sent"]
        assert (
            requests[-1]["model_effort"] == "medium"
            and requests[-1]["model_label"] == "GPT-6.1-Sol"
        )
        screen = (
            "› Ask Codex to do anything\n──────────────────────────────\n"
            "  GPT-6.1-Sol medium · ~/synthetic-path\n"
            "  ← for agents · ? for shortcuts"
        )
        applied_model = await pool.call(
            "owner",
            "kiros_codex_model_status",
            {
                **compare,
                "expected_model": "priced-model",
            },
        )
        assert applied_model.structuredContent == {
            "status": "observed",
            "session": session,
            "generation": generation,
            "current_model": "priced-model",
            "current_effort": "medium",
            "current_model_matches": True,
        }
        assert not navigation["result"]["return_sent"]
        saved_count = len(requests)
        stale = await pool.call(
            "owner",
            "kiros_codex_model_status",
            {
                **compare,
                "expected_generation": "test:12345:old",
            },
        )
        assert stale.structuredContent["error"]["code"] == "session_selection_changed"
        assert len(requests) == saved_count
        policy.agents = [agent for agent in policy.agents if agent != "codex"]
        denied = await pool.call(
            "owner",
            "kiros_codex_model_status",
            {"pane_id": pane, "expected_pid": pid},
        )
        assert denied.structuredContent["error"]["code"] == "forbidden"
        assert len(requests) == saved_count
    finally:
        await pool.__aexit__(None, None, None)


async def test_authenticated_team_identity_roles_and_manual_work(http_bridge):
    bridge, _, pool = await setup_team(http_bridge)
    try:
        request = {
            "team_id": "gateway",
            "recipient": "local",
            "body": "Question",
            "kind": "question",
            "idempotency_key": "question-1",
        }
        sent = await pool.call("peer", "team_message_send", {"request": request})
        assert sent.structuredContent["sender"] == "other"
        forged = await pool.call(
            "peer", "team_message_send", {"request": {**request, "sender": "local"}}
        )
        assert forged.isError
        assignment = await pool.call(
            "peer",
            "team_work_create",
            {
                "request": {
                    "team_id": "gateway",
                    "assignee": "local",
                    "title": "Review",
                    "body": "Check it",
                    "idempotency_key": "review-1",
                }
            },
        )
        work = assignment.structuredContent
        assert work["assigned_by"] == "other" and work["state"] == "queued_manual"
        claimed = await pool.call(
            "owner",
            "team_work_claim",
            {
                "request": {
                    "team_id": "gateway",
                    "work_id": work["id"],
                    "idempotency_key": "claim-1",
                }
            },
        )
        assert claimed.structuredContent["state"] == "accepted_manual"
        completed = await pool.call(
            "owner",
            "team_work_complete",
            {
                "request": {
                    "team_id": "gateway",
                    "work_id": work["id"],
                    "result": "Reviewed",
                    "idempotency_key": "complete-1",
                }
            },
        )
        assert completed.structuredContent["state"] == "completed"
        shared = await pool.call(
            "peer",
            "team_work_get",
            {
                "team_id": "gateway",
                "work_id": work["id"],
            },
        )
        assert shared.structuredContent["result"] == "Reviewed"
        assert not shared.structuredContent["evidence"]["project_completion_verified"]
        role = {
            "team_id": "gateway",
            "member": "other",
            "role": "observer",
            "expected_revision": 1,
            "idempotency_key": "role-1",
        }
        denied = await pool.call("peer", "team_set_role", {"request": role})
        assert denied.structuredContent["error"]["code"] == "team_role_denied"
        changed = await pool.call("owner", "team_set_role", {"request": role})
        assert changed.structuredContent["revision"] == 2
        blocked = await pool.call(
            "peer",
            "team_message_send",
            {
                "request": {
                    **request,
                    "idempotency_key": "question-2",
                }
            },
        )
        assert blocked.structuredContent["error"]["code"] == "team_role_denied"
        assert not bridge.store.db.execute("SELECT id FROM tasks").fetchall()
    finally:
        await pool.__aexit__(None, None, None)


async def test_role_profiles_project_only_existing_session_authority(http_bridge):
    bridge, endpoint, pool = await setup_team(http_bridge)
    assigned, key = issue(bridge.store, "other", "test-agent")
    sibling, sibling_key = issue(bridge.store, "other", "test-agent")
    bridge.config.roles = RoleProfilesConfig.model_validate(
        {
            "housekeeper": {"principal": "other", "session_id": assigned},
            "products": {"kiros": {"observer": {"permissions": ["team.write"]}}},
        }
    )
    try:
        for connection, session in (
            ("assigned", (assigned, key)),
            ("sibling", (sibling, sibling_key)),
        ):
            await pool.connect(
                Peer(
                    connection,
                    url=endpoint,
                    token="other-test-" + "b" * 40,
                    session=":".join(session),
                )
            )
        arguments = {"team_id": "gateway", "product": "kiros"}
        selected = (await pool.call("assigned", "team_role_profiles", arguments)).structuredContent
        assert selected["assignments"] == [
            {
                "scope": "team",
                "team_id": "gateway",
                "principal": "other",
                "membership_role": "worker",
                "team_revision": 1,
                "agent": None,
                "caller_session_id": assigned,
                "managed_session": None,
            },
            {
                "role": "housekeeper",
                "scope": "global",
                "principal": "other",
                "agent": "test-agent",
                "session_id": assigned,
            },
        ]
        same_agent = (await pool.call("sibling", "team_role_profiles", arguments)).structuredContent
        assert [row["scope"] for row in same_agent["assignments"]] == ["team"]
        bridge.store.db.execute(
            "INSERT INTO team_sessions(team_id,principal,agent,adapter,session_id,cwd,"
            "state,generation,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("gateway", "other", "codex", "codex", "provider-17", "/private", "ready", 2, 0, 0),
        )
        current = (await pool.call("assigned", "team_role_profiles", arguments)).structuredContent
        binding = current["assignments"][0]
        assert binding["caller_session_id"] == assigned
        assert binding["managed_session"] == {
            "agent": "codex",
            "session_id": "provider-17",
            "generation": 2,
            "state": "ready",
        }
        bridge.store.db.execute(
            "UPDATE team_sessions SET state='cleared' WHERE team_id=? AND principal=?",
            ("gateway", "other"),
        )
        cleared = (await pool.call("assigned", "team_role_profiles", arguments)).structuredContent
        assert cleared["assignments"][0]["managed_session"] is None
        changed = await pool.call(
            "owner",
            "team_set_role",
            {
                "request": {
                    "team_id": "gateway",
                    "member": "other",
                    "role": "observer",
                    "expected_revision": 1,
                    "idempotency_key": "role-observer",
                }
            },
        )
        assert changed.structuredContent["revision"] == 2
        view = (await pool.call("sibling", "team_role_profiles", arguments)).structuredContent
        assert view["assignments"][0]["membership_role"] == "observer"
        observer = next(role for role in view["profiles"] if role["id"] == "observer")
        assert "team.write" in observer["permissions"]
        denied = await pool.call(
            "sibling",
            "team_message_send",
            {
                "request": {
                    "team_id": "gateway",
                    "recipient": "local",
                    "body": "Attempt",
                    "idempotency_key": "observer-cannot-send",
                }
            },
        )
        assert denied.structuredContent["error"]["code"] == "team_role_denied"
        assert end(bridge.store, assigned)
        revoked = await pool.call("assigned", "team_role_profiles", arguments)
        assert revoked.structuredContent["error"]["code"] == "session_unauthorized"
        bridge.config.principals["other"].capabilities.remove("team.read")
        forbidden = await pool.call("peer", "team_role_profiles", {})
        assert forbidden.structuredContent["error"]["code"] == "forbidden"
        assert not bridge.store.db.execute("SELECT id FROM tasks").fetchall()
    finally:
        await pool.__aexit__(None, None, None)


async def test_mcp_coordinator_self_demotion_retry_obeys_read_grant(http_bridge):
    bridge, _, pool = await setup_team(http_bridge, coordinator="other")
    request = {
        "team_id": "gateway",
        "member": "local",
        "role": "coordinator",
        "active": True,
        "expected_revision": 1,
        "idempotency_key": "mcp-coordinator-handoff",
    }
    try:
        first = await pool.call("peer", "team_set_role", {"request": request})
        assert first.structuredContent["coordinator"] == "local"
        assert first.structuredContent["revision"] == 2
        role_changes = bridge.store.db.execute(
            "SELECT count(*) FROM team_events WHERE team_id=? AND kind='team.role_changed'",
            ("gateway",),
        ).fetchone()[0]
        assert role_changes == 1

        # The old coordinator can read back its exact operation after losing
        # manage rights, without repeating the write.
        replay = await pool.call("peer", "team_set_role", {"request": request})
        assert replay.structuredContent["coordinator"] == "local"
        assert replay.structuredContent["revision"] == 2
        assert (
            bridge.store.db.execute(
                "SELECT count(*) FROM team_events WHERE team_id=? AND kind='team.role_changed'",
                ("gateway",),
            ).fetchone()[0]
            == role_changes
        )

        # A real team the actor does not belong to remains invisible through
        # an idempotent role request, including when the key matches another team.
        foreign_team = await pool.call(
            "owner",
            "team_create",
            {
                "request": {
                    "team_id": "private-gateway",
                    "name": "Private gateway",
                    "members": {"local": "worker"},
                    "coordinator": "local",
                    "idempotency_key": "create-private-gateway",
                }
            },
        )
        assert foreign_team.structuredContent["id"] == "private-gateway"
        foreign = await pool.call(
            "peer",
            "team_set_role",
            {"request": {**request, "team_id": "private-gateway"}},
        )
        assert foreign.structuredContent["error"]["code"] == "not_found"
        assert not {"members", "revision", "coordinator"} & foreign.structuredContent.keys()

        changed = await pool.call(
            "peer",
            "team_set_role",
            {"request": {**request, "role": "worker"}},
        )
        assert changed.structuredContent["error"]["code"] == "idempotency_conflict"
        assert not {"members", "revision", "coordinator"} & changed.structuredContent.keys()

        # Idempotency records are principal-scoped: another actor cannot read
        # the first actor's receipt and receives no team snapshot.
        other_actor = await pool.call("owner", "team_set_role", {"request": request})
        assert other_actor.structuredContent["error"]["code"] == "team_revision_conflict"
        assert not {"members", "revision", "coordinator"} & other_actor.structuredContent.keys()

        bridge.config.principals["other"].capabilities = [
            capability
            for capability in bridge.config.principals["other"].capabilities
            if capability != "team.read"
        ]
        denied = await pool.call("peer", "team_set_role", {"request": request})
        assert denied.structuredContent["error"]["code"] == "forbidden"
        assert not {"members", "revision", "coordinator"} & denied.structuredContent.keys()
        assert (
            bridge.store.db.execute(
                "SELECT count(*) FROM team_events WHERE team_id=? AND kind='team.role_changed'",
                ("gateway",),
            ).fetchone()[0]
            == role_changes
        )
        denied_read = await pool.call("peer", "team_get", {"team_id": "gateway"})
        assert denied_read.structuredContent["error"]["code"] == "forbidden"
    finally:
        await pool.__aexit__(None, None, None)


async def test_team_cli_calls_real_authenticated_service(http_bridge, tmp_path):
    _, endpoint, pool = await setup_team(http_bridge)
    config_file = tmp_path / "client.toml"
    config_file.write_text(
        'host="127.0.0.1"\nport='
        + endpoint.split(":")[2].split("/")[0]
        + '\n[principals.local]\ntoken_env="BRIDGE_TEST_TOKEN"\n'
    )

    env = os.environ.copy()
    env.pop("KIRABRIDGE_SESSION_FILE", None)

    async def command(*arguments):
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "kirabridge.cli",
            "--config",
            str(config_file),
            "team",
            *arguments,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await process.communicate()
        assert process.returncode == 0, (stdout.decode(), stderr.decode())
        return json.loads(stdout)

    try:
        teams = await command("list")
        assert teams["teams"][0]["id"] == "gateway"
        roles = await command("roles", "gateway", "--product", "kiros")
        assert roles["assignments"][0]["membership_role"] == "coordinator"
        sent = await command("send", "gateway", "other", "CLI Unicode ü", "--key", "cli-msg")
        assert sent["sender"] == "local"
        same = await command("send", "gateway", "other", "CLI Unicode ü", "--key", "cli-msg")
        assert same["id"] == sent["id"]
        work = await command("assign", "gateway", "other", "CLI request", "--key", "cli-work")
        board = await command("work", "gateway")
        assert board["work"][0]["id"] == work["id"]
    finally:
        await pool.__aexit__(None, None, None)


@pytest.mark.parametrize("name", ["Bad Worker", "../worker", "x" * 42])
def test_operator_roster_rejects_ambiguous_identities(name):
    with pytest.raises(ValueError):
        TeamConfig(workers={name: TeamWorkerConfig()})


def test_automatic_worker_requires_operator_fixed_absolute_directory():
    with pytest.raises(ValueError):
        TeamWorkerConfig(agent="codex", cwd="relative")


async def test_all_seven_authenticated_agent_identities_can_address_each_other(
    http_bridge, monkeypatch
):
    bridge, endpoint = http_bridge
    names = ("chatgpt", "codex", "grok", "opencode", "claude", "gemini", "copilot")
    bridge.config.team = TeamConfig(
        enabled=True, workers={name: TeamWorkerConfig() for name in ("local", *names)}
    )
    bridge.config.principals["local"].approval_mode = "automatic"
    bridge.config.principals["local"].capabilities += ["team.manage", "team.read", "team.write"]
    async with MCPClientPool() as pool:
        await pool.connect(Peer("owner", url=endpoint, token="local-test-" + "a" * 40))
        for name in names:
            variable = "KB_TEAM_MATRIX_" + name.upper()
            token = "matrix-" + name + "-" + "x" * 40
            monkeypatch.setenv(variable, token)
            bridge.config.principals[name] = PrincipalConfig(
                approval_mode="automatic",
                capabilities=["team.read", "team.write"],
                token_env=variable,
            )
            await pool.connect(Peer(name, url=endpoint, token=token))
        created = await pool.call(
            "owner",
            "team_create",
            {
                "request": {
                    "team_id": "matrix",
                    "name": "Every agent to every agent",
                    "members": {name: "worker" for name in names},
                    "coordinator": "chatgpt",
                    "idempotency_key": "matrix-create",
                }
            },
        )
        assert created.structuredContent["coordinator"] == "chatgpt"
        for sender in names:
            for target in names:
                if sender == target:
                    continue
                key = sender + "-to-" + target
                message = await pool.call(
                    sender,
                    "team_message_send",
                    {
                        "request": {
                            "team_id": "matrix",
                            "recipient": target,
                            "body": key,
                            "idempotency_key": key,
                        }
                    },
                )
                assert message.structuredContent["sender"] == sender
                assigned = await pool.call(
                    sender,
                    "team_work_create",
                    {
                        "request": {
                            "team_id": "matrix",
                            "assignee": target,
                            "title": key,
                            "body": "Shared test",
                            "idempotency_key": key,
                        }
                    },
                )
                assert assigned.structuredContent["assigned_by"] == sender
                assert assigned.structuredContent["assignee"] == target
        assert bridge.store.db.execute("SELECT count(*) FROM team_messages").fetchone()[0] == 42
        assert bridge.store.db.execute("SELECT count(*) FROM team_work").fetchone()[0] == 42
        assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0


def client_config(tmp_path, endpoint):
    config_file = tmp_path / "client.toml"
    port = endpoint.split(":")[2].split("/")[0]
    config_file.write_text(
        'host="127.0.0.1"\nport=' + port + '\n[principals.local]\ntoken_env="BRIDGE_TEST_TOKEN"\n'
    )
    return config_file


async def team_command(config_file, *arguments):
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "kirabridge.cli",
        "--config",
        str(config_file),
        "team",
        *arguments,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=os.environ.copy(),
    )
    stdout, stderr = await process.communicate()
    return process.returncode, stdout, stderr


def fill_work(bridge, count=60):
    bridge.config.team.max_pending_per_member = count
    for index in range(count):
        bridge.teams.delegate(
            "local",
            TeamWorkCreate(
                team_id="gateway",
                assignee="other",
                title=f"item {index}",
                body="paging",
                idempotency_key=f"page-{index}",
            ),
        )


async def test_team_work_cli_pages_past_the_default_fifty(http_bridge, tmp_path):
    bridge, endpoint, pool = await setup_team(http_bridge)
    config_file = client_config(tmp_path, endpoint)
    try:
        fill_work(bridge)
        code, stdout, stderr = await team_command(config_file, "work", "gateway")
        assert code == 0, stderr.decode()
        board = json.loads(stdout)
        assert [item["title"] for item in board["work"]] == [f"item {index}" for index in range(50)]
        assert board["next_after"] == board["work"][-1]["seq"]
        assert board["next_cursor"] == board["next_after"]
        code, stdout, stderr = await team_command(
            config_file, "work", "gateway", "--after", str(board["next_after"])
        )
        assert code == 0, stderr.decode()
        rest = json.loads(stdout)
        assert [item["title"] for item in rest["work"]] == [
            f"item {index}" for index in range(50, 60)
        ]
        assert "next_after" not in rest
        assert rest["next_cursor"] == rest["work"][-1]["seq"]
    finally:
        await pool.__aexit__(None, None, None)


async def test_team_work_cli_latest_returns_the_newest_five_ascending(http_bridge, tmp_path):
    bridge, endpoint, pool = await setup_team(http_bridge)
    config_file = client_config(tmp_path, endpoint)
    try:
        fill_work(bridge)
        code, stdout, stderr = await team_command(config_file, "work", "gateway", "--latest", "5")
        assert code == 0, stderr.decode()
        latest = json.loads(stdout)
        assert [item["title"] for item in latest["work"]] == [
            f"item {index}" for index in range(55, 60)
        ]
        sequences = [item["seq"] for item in latest["work"]]
        assert sequences == sorted(sequences) and len(set(sequences)) == 5
        assert "next_after" not in latest
    finally:
        await pool.__aexit__(None, None, None)


@pytest.mark.parametrize(
    ("flag", "value"),
    [("--limit", "0"), ("--limit", "101"), ("--latest", "0"), ("--latest", "101")],
)
def test_team_work_cli_rejects_invalid_limit_and_latest(flag, value):
    process = subprocess.run(
        [sys.executable, "-m", "kirabridge.cli", "team", "work", "gateway", flag, value],
        capture_output=True,
        text=True,
        check=False,
    )
    assert process.returncode != 0
    assert "unrecognized arguments" not in process.stderr
    assert flag in process.stderr


async def test_kiros_host_sessions_checks_team_and_inspect_before_observing(
    http_bridge, monkeypatch
):
    from kirabridge import kiros_workspace
    from kirabridge.session_identity import end, issue

    bridge, _, pool = await setup_team(http_bridge)
    reads = []
    session_id, _ = issue(bridge.store, "codex", "codex")

    def observe(team_id, legacy_observer):
        reads.append(team_id)
        return {
            "source_status": "observed",
            "profiles": [
                {
                    "session": {"id": session_id, "pid": None},
                    "cli": "codex",
                    "state": "unknown",
                    "work_state": "unknown",
                    "legacy_process_observation": {"pid": 42, "generation": "sample"},
                }
            ],
        }

    monkeypatch.setattr(kiros_workspace, "team_host_sessions", observe)
    policy = bridge.config.principals["other"]
    policy.capabilities = [value for value in policy.capabilities if value != "session.inspect"]
    try:
        denied = await pool.call("peer", "team_kiros_sessions", {"team_id": "gateway"})
        assert "error" in denied.structuredContent
        policy.capabilities.append("session.inspect")
        foreign = await pool.call("peer", "team_kiros_sessions", {"team_id": "unlinked-fake"})
        assert foreign.structuredContent["error"]["code"] == "not_found"
        assert not reads
        result = await pool.call("peer", "team_kiros_sessions", {"team_id": "gateway"})
        assert result.structuredContent["source_status"] == "observed"
        assert result.structuredContent["team_id"] == "gateway"
        assert reads == ["gateway"]
        profile = result.structuredContent["profiles"][0]
        assert (profile["state"], profile["work_state"]) == ("running", "unknown")
        assert profile["session"]["pid"] == 42
        assert end(bridge.store, session_id)
        ended = await pool.call("peer", "team_kiros_sessions", {"team_id": "gateway"})
        profile = ended.structuredContent["profiles"][0]
        assert profile["state"] == "unknown"
        assert profile["session"]["pid"] is None
        assert "legacy_process_observation" not in profile
    finally:
        await pool.__aexit__(None, None, None)


async def test_coordinator_status_uses_selected_kiros_profile(http_bridge, monkeypatch):
    from kirabridge import kiros_workspace

    bridge, _, pool = await setup_team(http_bridge, coordinator="other")
    target, _ = issue(bridge.store, "other", "other")
    sibling, _ = issue(bridge.store, "other", "other")
    running = True
    selected = True
    profiles = [
        {
            "role": "worker",
            "state": "running",
            "cli": "other",
            "member_id": "sibling",
            "session": {"id": sibling, "pid": 42, "generation": "sibling-generation"},
        },
        {
            "role": "coordinator",
            "state": "running",
            "cli": "other",
            "member_id": "target",
            "session": {"id": target, "pid": 43, "generation": "target-generation"},
        },
    ]

    def observe(team_id, legacy_observer):
        assert team_id == "gateway"
        return {
            "source_status": "observed",
            "workspace_selected": selected,
            "workspace_id": "workspace",
            "profiles": profiles if running else profiles[:1],
        }

    monkeypatch.setattr(kiros_workspace, "team_host_sessions", observe)
    policy = bridge.config.principals["local"]
    policy.capabilities = [value for value in policy.capabilities if value != "session.inspect"]

    async def status(tool="team_coordinator_status"):
        report = await pool.call("owner", tool, {"team_id": "gateway"})
        return report.structuredContent

    try:
        assert "kiros_coordinator" not in await status()
        policy.capabilities.append("session.inspect")
        observed = await status("coordinator_status")
        assert observed["coordinator"] == "other"
        assert observed["session"] is None
        assert observed["kiros_coordinator"] == {
            "session_id": target,
            "pid": 43,
            "generation": "target-generation",
            "workspace_id": "workspace",
            "member_id": "target",
            "addressing": "recipient_session",
        }
        selected = False
        assert "kiros_coordinator" not in await status()
        selected = True
        running = False
        assert "kiros_coordinator" not in await status()
        running = True
        assert end(bridge.store, target)
        assert "kiros_coordinator" not in await status()
    finally:
        await pool.__aexit__(None, None, None)


async def test_kiros_team_setup_uses_team_authority(http_bridge, monkeypatch):
    from uuid import uuid4

    from kirabridge import kiros_team_setup, kiros_workspace

    bridge, _, pool = await setup_team(http_bridge)
    prepared = []
    saved = []

    async def verify(request, config):
        prepared.append(request.workspace_id)

    def save(request):
        saved.append(request.workspace_id)
        return {
            "workspace_id": str(request.workspace_id),
            "state": "saved",
            "start_state": "not_requested",
        }

    scoped_reads = []

    async def choices(cli, config, **options):
        if options:
            scoped_reads.append(options)
        return {"cli": cli, "models": ["catalogue-model"]}

    monkeypatch.setattr(kiros_workspace, "member_models", choices)
    monkeypatch.setattr(kiros_team_setup, "prepare", verify)
    monkeypatch.setattr(kiros_team_setup, "save", save)
    workspace_id, member_id = str(uuid4()), str(uuid4())
    linked = {"id": workspace_id, "bridgeTeamID": "gateway", "members": [{"id": member_id}]}
    monkeypatch.setattr(kiros_team_setup, "_read_workspace", lambda: {"teams": [linked]})
    request = {
        "team_id": "gateway",
        "workspace_id": workspace_id,
        "name": "KirOS",
        "members": [],
        "idempotency_key": "kir-same-request",
    }
    try:
        # A team member may read but cannot change a different owner's roster.
        denied = await pool.call("peer", "team_kiros_create", {"request": request})
        assert denied.structuredContent is not None, denied.content
        assert denied.structuredContent["error"]["code"] == "team_role_denied"
        assert not prepared and not saved

        owner = bridge.config.principals["local"]
        owner.capabilities.append("agent.inspect")
        owner.agents = ["codex"]
        models = await pool.call(
            "owner", "team_kiros_models", {"team_id": "gateway", "cli": "codex"}
        )
        assert models.structuredContent == {"cli": "codex", "models": ["catalogue-model"]}
        unavailable = await pool.call(
            "owner", "team_kiros_models", {"team_id": "gateway", "cli": "grok"}
        )
        assert unavailable.structuredContent["error"]["code"] == "kiros_model_unconfirmed"

        named = {
            "team_id": "gateway",
            "cli": "codex",
            "workspace_id": workspace_id,
            "member_id": member_id,
        }
        peer = bridge.config.principals["other"]
        peer.capabilities.append("agent.inspect")
        peer.agents = ["codex"]
        denied_read = await pool.call("peer", "team_kiros_models", named)
        assert denied_read.structuredContent["error"]["code"] == "team_role_denied"
        wrong_workspace = await pool.call(
            "owner", "team_kiros_models", {**named, "workspace_id": str(uuid4())}
        )
        assert wrong_workspace.structuredContent["error"]["code"] == "kiros_team_conflict"
        assert not scoped_reads
        selected = await pool.call("owner", "team_kiros_models", named)
        assert selected.structuredContent == {
            "cli": "codex",
            "models": ["catalogue-model"],
            "workspace_revision": kiros_team_setup.digest(linked),
        }
        (read,) = scoped_reads
        assert str(read["workspace_id"]) == workspace_id and str(read["member_id"]) == member_id
        assert read["load_workspace"]() == {"teams": [linked]}

        restricted = {
            **request,
            "members": [
                {"member_id": str(uuid4()), "cli": "grok", "role": "worker", "model": "grok"}
            ],
        }
        denied_write = await pool.call("owner", "team_kiros_create", {"request": restricted})
        assert denied_write.structuredContent["error"]["code"] == "kiros_model_unconfirmed"
        assert not prepared and not saved

        owner.approval_mode = "ask"
        pending = await pool.call("owner", "team_kiros_create", {"request": request})
        assert pending.structuredContent["error"]["code"] == "approval_required"
        assert not prepared and not saved
        owner.approval_mode = "automatic"

        done = await pool.call("owner", "team_kiros_create", {"request": request})
        assert done.structuredContent == {
            "workspace_id": str(workspace_id),
            "state": "saved",
            "start_state": "not_requested",
        }
        assert prepared == saved == [workspace_id]
        from kirabridge.bridge_core.models import BridgeError

        def no_saved_team(request):
            raise BridgeError("kiros_save_unconfirmed", "Team was deleted")

        monkeypatch.setattr(kiros_team_setup, "read_existing", no_saved_team)
        replay = await pool.call("owner", "team_kiros_create", {"request": request})
        assert replay.structuredContent["error"]["code"] == "kiros_save_unconfirmed"
        assert prepared == saved == [workspace_id]
    finally:
        await pool.__aexit__(None, None, None)


async def test_kiros_named_worker_switch_requires_current_price_and_revision(
    http_bridge, monkeypatch, tmp_path
):
    import os
    from uuid import uuid4

    from kirabridge import kiros_team_setup, kiros_workspace
    from kirabridge.mcp_gateway.proxy import DaemonConnection

    host = pytest.importorskip("kiros.host")
    monkeypatch.setenv("KIROS_WORKSPACE_FILE", str(tmp_path / "model-test-workspace.json"))
    monkeypatch.setattr(host, "team_role_profiles", lambda: None)
    workspace_id, member_id = str(uuid4()).upper(), str(uuid4()).upper()
    access = {"providerID": "openrouter", "accessID": "B"}
    with host.edit() as workspace:
        team = host.create_team(workspace, "Test", bridge_team_id="gateway", team_id=workspace_id)
        host.add_member(
            team,
            "kiros",
            name="Worker",
            model="free-model",
            role="worker",
            member_id=member_id,
            create_pane=False,
        )
        team["members"][0]["accessReference"] = access

    from kiros import cli, coordinator, host_session
    from kiros.session import Session

    credential = tmp_path / "synthetic-kiros-session.json"
    credential.write_text('{"session":"kiros#7"}')
    monkeypatch.setenv(coordinator.SESSION_ENVIRONMENT, str(credential))
    registry = [
        {
            "id": "kiros#7",
            "bridge_session": "kiros#7",
            "pid": os.getpid(),
            "team_id": workspace_id,
            "member_id": member_id,
            "cli": "kiros",
            "state": "running",
        }
    ]
    monkeypatch.setattr(host_session, "read_registry", lambda: registry)
    sent = []

    async def engine(**_):
        model = host.load()["teams"][0]["members"][0]["model"]
        return coordinator.Engine(
            "route",
            model,
            (coordinator.Model(model, model == "paid-model", False),),
            (),
        )

    async def ask(agent, prompt, *, model, **_):
        assert agent == "route"
        sent.append((model, prompt))
        return {"state": "completed", "result": {"text": "synthetic answer"}}

    monkeypatch.setattr(coordinator, "engine", engine)
    monkeypatch.setattr(coordinator, "ask", ask)
    runtime, session = cli.Runtime({}, agent="route"), Session()
    first = await cli.execute_turn(session, "Initial message", runtime)
    assert first.success and sent == [("free-model", "Initial message")]
    session.record("Initial message", first.answer, first.evidence)

    price = {"free": False, "input": "0.04", "output": "0.18"}
    access_binding = "a" * 64

    async def models(cli, config, **options):
        assert cli == "kiros" and str(options["member_id"]).upper() == member_id
        return {
            "credential_status": "configured_access",
            "access_binding": access_binding,
            "models": ["paid-model"],
            "pricing": {"paid-model": price},
        }

    monkeypatch.setattr(kiros_workspace, "member_models", models)
    bridge, endpoint, pool = await setup_team(http_bridge)
    proxy = DaemonConnection(pool, Peer("owner", url=endpoint, token="local-test-" + "a" * 40))
    owner = bridge.config.principals["local"]
    owner.capabilities.append("agent.inspect")
    owner.agents = ["kiros"]
    try:
        scope = {"team_id": "gateway", "workspace_id": workspace_id, "member_id": member_id}
        tools = {tool.name: tool for tool in await proxy.list_tools()}
        assert tools["team_kiros_models"].annotations.readOnlyHint is True
        assert tools["team_kiros_set_model"].annotations.readOnlyHint is False
        choice = await proxy.call_tool("team_kiros_models", {**scope, "cli": "kiros"})
        initial = host.load()
        change = {
            **scope,
            "model": "paid-model",
            "expected_revision": choice.structuredContent["workspace_revision"],
            "expected_access_binding": choice.structuredContent["access_binding"],
            "expected_pricing": {**price, "input": "0.01"},
        }
        wrong = await proxy.call_tool("team_kiros_set_model", {"request": change})
        assert wrong.structuredContent["error"]["code"] == "kiros_model_unconfirmed"
        assert host.load() == initial
        change["expected_pricing"] = price
        access_binding = "b" * 64
        remapped = await proxy.call_tool("team_kiros_set_model", {"request": change})
        assert remapped.structuredContent["error"]["code"] == "kiros_model_unconfirmed"
        assert host.load() == initial
        change["expected_access_binding"] = access_binding
        owner.approval_mode = "ask"
        no_approval = await proxy.call_tool("team_kiros_set_model", {"request": change})
        assert no_approval.structuredContent["error"]["code"] == "approval_required"
        assert host.load() == initial
        owner.approval_mode = "automatic"
        accepted = await proxy.call_tool("team_kiros_set_model", {"request": change})
        assert accepted.structuredContent["state"] == "saved", accepted.structuredContent
        expected = initial["teams"][0]
        expected["members"][0]["model"] = "paid-model"
        assert host.load() == initial
        assert accepted.structuredContent["workspace_revision"] == kiros_team_setup.digest(expected)
        following = await cli.execute_turn(session, "Next message", runtime)
        assert following.success and [model for model, _ in sent] == ["free-model", "paid-model"]
        assert all(
            text in sent[1][1] for text in ("Initial message", "synthetic answer", "Next message")
        )
        registry.clear()
        rejected = await cli.execute_turn(session, "Lost binding", runtime)
        assert rejected.error == "model.workspace_unconfirmed" and len(sent) == 2

        stale = await proxy.call_tool("team_kiros_set_model", {"request": change})
        assert stale.structuredContent["error"]["code"] == "kiros_team_changed"
        assert host.load() == initial
    finally:
        await pool.__aexit__(None, None, None)


async def test_mcp_creates_named_kiros_profile_only_for_owner_and_exact_account(
    http_bridge, monkeypatch, tmp_path
):
    from uuid import uuid4

    from test_openrouter_adapter import _config, _tollgate_catalog_reader

    from kirabridge.agent_manager import tollgate_catalog, tollgate_gate
    from kirabridge.bridge_core.config import AgentConfig, WorkflowControlConfig

    host = pytest.importorskip("kiros.host")
    monkeypatch.setenv("KIROS_WORKSPACE_FILE", str(tmp_path / "workspace.json"))
    monkeypatch.setattr(host, "team_role_profiles", lambda: None)
    bridge, _, pool = await setup_team(http_bridge, coordinator="other")
    try:
        for actor in ("local", "other", "kiros"):
            policy = bridge.config.principals.setdefault(actor, PrincipalConfig())
            policy.capabilities.append("agent.inspect")
            policy.agents = ["kiros", "routed"]
        workspace_id, member_id = str(uuid4()), str(uuid4())
        model = "deepseek/deepseek-v4.1-flash"
        ref = "env:OPENROUTER_API_KEY_TEST_NAMED_SETUP"
        bridge.config.agents["kiros"] = AgentConfig(kind="kiros")
        bridge.config.agents["routed"] = _config(
            model=model,
            openrouter_fallback_models=[],
            openrouter_allow_paid=True,
            openrouter_paid_max_output_tokens=16,
            openrouter_paid_max_prompt_bytes=4096,
            openrouter_paid_max_cost_usd="0.001",
            openrouter_credential_routes={model: {"sources": [{"reference": ref}]}},
        )
        bridge.config.workflow_control = WorkflowControlConfig.model_validate(
            {
                "openrouter_workers": {
                    member_id: {
                        "workspace_id": workspace_id,
                        "profile": "routed",
                        "project_id": "test",
                        "workflow_id": "synthetic-job",
                        "consumer_id": "synthetic-worker",
                        "accounts": {"B": ref},
                    }
                },
            }
        )
        catalogue = _tollgate_catalog_reader(model)
        reads = []

        async def read(_config, provider, ids):
            reads.append((provider, ids))
            result = await catalogue.read_openrouter(ids)
            result["models"][0]["capabilities"] = ["text"]
            return result

        monkeypatch.setattr(tollgate_catalog.TollGateModelCatalogReader, "read_provider", read)
        monkeypatch.setattr(
            tollgate_gate, "read_account_balance", lambda *args: {"status": "unavailable"}
        )
        member = {
            "member_id": member_id,
            "cli": "kiros",
            "role": "worker",
            "model": model,
            "named_access": {
                "account_id": "B",
                "expected_pricing": {
                    "free": False,
                    "input": "0.0498",
                    "output": "0.1992",
                },
            },
        }
        request = {
            "team_id": "gateway",
            "workspace_id": workspace_id,
            "name": "KirOS",
            "members": [member],
            "idempotency_key": "named-profile",
        }
        denied = await pool.call("peer", "team_kiros_create", {"request": request})
        assert denied.structuredContent["error"]["code"] == "team_role_denied"
        wrong_member = {**member, "named_access": {**member["named_access"], "account_id": "A"}}
        wrong = await pool.call(
            "owner", "team_kiros_create", {"request": {**request, "members": [wrong_member]}}
        )
        assert wrong.structuredContent["error"]["code"] == "kiros_model_unconfirmed"
        assert not reads and not host.workspace_path().exists()

        query = {
            "team_id": "gateway",
            "cli": "kiros",
            "workspace_id": workspace_id,
            "member_id": member_id,
            "account_id": "B",
        }
        denied_quote = await pool.call("peer", "team_kiros_models", query)
        assert denied_quote.structuredContent["error"]["code"] == "team_role_denied"
        wrong_quote = await pool.call("owner", "team_kiros_models", {**query, "account_id": "A"})
        assert wrong_quote.structuredContent["status"] == "unavailable"
        assert not reads

        quote = await pool.call("owner", "team_kiros_models", query)
        assert quote.structuredContent["credential_status"] == "configured_access"
        assert quote.structuredContent["workspace_revision"] is None
        assert quote.structuredContent["pricing"] == {
            model: {"free": False, "input": "0.0498", "output": "0.1992"},
        }
        assert not host.workspace_path().exists()

        saved = await pool.call("owner", "team_kiros_create", {"request": request})
        assert saved.structuredContent["state"] == "saved", saved.structuredContent
        assert saved.structuredContent["start_state"] == "not_requested"
        (team,) = host.load()["teams"]
        assert team["members"][0]["accessReference"] == {
            "providerID": "openrouter",
            "accessID": "B",
        }
        assert team["layout"]["panes"] == []
        before = host.workspace_path().read_bytes()
        replay = await pool.call("owner", "team_kiros_create", {"request": request})
        assert replay.structuredContent["state"] == "already_saved"
        assert (
            host.workspace_path().read_bytes() == before and reads == [("openrouter", [model])] * 2
        )
        used_id = await pool.call("owner", "team_kiros_models", query)
        assert used_id.structuredContent["error"]["code"] == "kiros_team_conflict"
    finally:
        await pool.__aexit__(None, None, None)
