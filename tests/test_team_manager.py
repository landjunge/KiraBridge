import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError
from test_mcp import http_bridge  # noqa: F401

from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
from kirabridge.audit_manager import verify
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import (
    AgentConfig,
    TeamConfig,
    TeamWorkerConfig,
    VisibleTerminalBinding,
)
from kirabridge.bridge_core.models import BridgeError, State, TaskRequest, canonical, digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.operator_application import operator_application
from kirabridge.task_manager.store import SCHEMA_VERSION
from kirabridge.team_manager import TeamManager
from kirabridge.team_manager.models import (
    TeamCreate,
    TeamMessageSend,
    TeamRoleSet,
    TeamSessionClear,
    TeamSessionGet,
    TeamWorkClaim,
    TeamWorkComplete,
    TeamWorkCreate,
    TeamWorkReprocess,
)


@pytest.fixture
def domain(bridge, config):
    for name in ("local", "codex", "grok", "chatgpt", "observer", "outsider"):
        policy = config.principals["local"].model_copy(deep=True)
        policy.capabilities += ["team.manage", "team.read", "team.write"]
        policy.approval_mode = "automatic"
        config.principals[name] = policy
    root = config.principals["local"].roots[0]
    config.agents = {name: AgentConfig(kind="codex") for name in ("codex", "grok")}
    config.team = TeamConfig(
        enabled=True,
        workers={
            "local": TeamWorkerConfig(),
            "chatgpt": TeamWorkerConfig(),
            "observer": TeamWorkerConfig(),
            "codex": TeamWorkerConfig(agent="codex", cwd=root),
            "grok": TeamWorkerConfig(agent="grok", cwd=root),
        },
    )
    manager = TeamManager(bridge)
    manager.create("local", create())
    return manager


def create(**changes):
    return TeamCreate(
        **{
            "team_id": "test-team",
            "name": "KiraBridge team",
            "members": {
                "local": "worker",
                "codex": "worker",
                "grok": "worker",
                "chatgpt": "coordinator",
                "observer": "observer",
            },
            "coordinator": "chatgpt",
            "idempotency_key": "create",
            **changes,
        }
    )


def test_operator_roster_removal_revokes_existing_shared_read_access(domain):
    shared = domain.delegate("local", work())
    domain.config.team.workers.pop("codex")
    for read in (
        lambda: domain.list("codex"),
        lambda: domain.get("codex", "test-team"),
        lambda: domain.messages("codex", "test-team"),
        lambda: domain.work_get("codex", "test-team", shared["id"]),
    ):
        with pytest.raises(BridgeError):
            read()


def work(**changes):
    return TeamWorkCreate(
        **{
            "team_id": "test-team",
            "assignee": "codex",
            "title": "Test work",
            "body": "Intentional shared request",
            "idempotency_key": "work",
            **changes,
        }
    )


def test_assignment_availability_distinguishes_registration_receipt_and_adapter(domain):
    domain.config.principals["qwen3"] = domain.config.principals["chatgpt"].model_copy(deep=True)
    domain.config.team.workers["qwen3"] = TeamWorkerConfig()
    domain.store.db.execute(
        "INSERT INTO team_members VALUES(?,?,?,?)", ("test-team", "qwen3", "worker", 1)
    )
    domain.config.agents["grok"] = AgentConfig(kind="fixture_missing_adapter")

    before = domain.get("local", "test-team")["members"]
    assert before["qwen3"]["availability"]["status"] == "unknown"
    assert not before["qwen3"]["availability"]["usable_for_input"]
    assert before["grok"]["availability"]["status"] == "unavailable"
    assert before["grok"]["availability"]["reason"] == "adapter_unavailable"

    queued = domain.delegate("local", work(assignee="chatgpt"))
    assert queued["state"] == "queued_manual"
    assert queued["assignee_availability"]["status"] == "unknown"
    domain.work_claim(
        "chatgpt",
        TeamWorkClaim(team_id="test-team", work_id=queued["id"], idempotency_key="claim-proof"),
    )
    available = domain.get("local", "test-team")["members"]["chatgpt"]["availability"]
    assert available["status"] == "unknown"
    assert available["reason"] == "authenticated_receipt_observed"
    assert available["receipt_observed_at"] > 0
    assert not available["usable_for_input"]

    stale = time.time() - domain.config.queue_stale_seconds - 1
    domain.store.db.execute("UPDATE team_events SET at=? WHERE kind='team.work_received'", (stale,))
    members = domain.get("local", "test-team")["members"]
    assert members["chatgpt"]["availability"]["status"] == "unknown"
    assert members["chatgpt"]["availability"]["receipt_observed_at"] == stale


@pytest.mark.parametrize(
    "started_evidence, positive",
    [
        ({"evidence_type": "native_codex_turn_dispatch"}, False),
        ({"event": "agent_message_chunk", "session_id": "unqualified-acp-stream"}, False),
        ({"evidence_type": "local_process_spawned", "pid": 777}, True),
        ({"event": "turn.started", "session_id": "fixture-session"}, True),
    ],
)
def test_assignment_busy_requires_current_sealed_started_run(domain, started_evidence, positive):
    def activity(principal="codex"):
        view = domain.get("local", "test-team")
        return view["members"][principal]["availability"].get("activity")

    assignment = domain.delegate("local", work())
    assert activity() is None
    claimed = domain.claim(assignment["id"])
    agent = domain.config.team.workers["codex"]
    request = TaskRequest(
        task_id=claimed["core_task_id"],
        idempotency_key=claimed["core_task_id"],
        operation="agent.execute",
        arguments={"agent": agent.agent, "cwd": agent.cwd, "prompt": "fixture task"},
    )
    domain.seal_request(assignment["id"], request)
    domain.bridge.prepare("codex", request)
    owner = domain.bridge.tasks.owner
    accepted = domain.store.claim_exact(owner, 30, request.task_id)
    domain.bind_task(assignment["id"], accepted)
    assert activity() is None

    domain.store.transition(request.task_id, State.RUNNING, started_evidence, owner=owner)
    domain.bind_task(assignment["id"], domain.store.get(request.task_id))
    assert activity() == ("busy" if positive else None)
    assert activity("grok") is None

    # Finishing Core first must clear the label even if the Team observer still says running.
    domain.store.transition(request.task_id, State.COMPLETED, {"result": "done"}, owner=owner)
    assert activity() is None


def test_assignment_busy_excludes_expired_or_foreign_core_lease(domain):
    assignment = domain.delegate("local", work())
    claimed = domain.claim(assignment["id"])
    observation = core(domain, claimed, state="running")
    task_id = observation["id"]
    now = time.time()
    db = domain.store.db
    db.execute(
        "UPDATE tasks SET receipt=?,started=?,lease_owner=?,lease_until=? WHERE id=?",
        ("fixture-receipt", now, domain.bridge.tasks.owner, now + 30, task_id),
    )
    db.execute(
        "INSERT INTO events(task_id,at,state,evidence) VALUES(?,?,'running',?)",
        (task_id, now, canonical({"event": "turn.started", "session_id": "fixture-session"})),
    )
    domain.bind_task(assignment["id"], domain.store.get(task_id))

    def active():
        return domain.get("local", "test-team")["members"]["codex"]["availability"].get("activity")

    assert active() == "busy"
    db.execute("UPDATE events SET at=? WHERE task_id=? AND state='running'", (now - 1, task_id))
    assert active() is None
    db.execute("UPDATE events SET at=? WHERE task_id=? AND state='running'", (now, task_id))
    for owner, expires in [("other-owner", now + 30), (domain.bridge.tasks.owner, now - 1)]:
        db.execute(
            "UPDATE tasks SET lease_owner=?,lease_until=? WHERE id=?", (owner, expires, task_id)
        )
        assert active() is None


async def test_assignment_readiness_requires_current_exact_checked_binding(
    http_bridge,  # noqa: F811
    domain,
    monkeypatch,
):
    bridge = domain.bridge
    handoffs = bridge.visible_handoffs
    domain.config.visible_handoffs.enabled = True
    domain.config.principals["local"].capabilities.append("session.inspect")
    domain.config.principals["codex"].capabilities += [
        "agent.execute",
        "session.inspect",
        "session.input",
        "terminal.execute",
    ]
    binding = VisibleTerminalBinding(
        pane_id="terminal:123:ttys004",
        expected_pid=345,
        agent_pid=789,
        ready_pattern="›",
    )
    domain.config.visible_handoffs.bindings["codex"] = binding
    terminal = SimpleNamespace(
        available=True,
        last_catalog_incomplete=False,
        read=AsyncMock(return_value="› "),
        catalog=AsyncMock(
            return_value=[
                {
                    "pane_id": binding.pane_id,
                    "expected_pid": binding.expected_pid,
                    "transport": "terminal_app",
                    "process_owner_verified": True,
                    "tty": "/dev/ttys004",
                    "processes": [{"pid": binding.agent_pid, "name": "codex"}],
                }
            ]
        ),
    )
    monkeypatch.setattr(bridge.sessions, "terminal_app", terminal)
    birth = "invalid"
    monkeypatch.setattr(
        handoffs,
        "generation_observer",
        lambda pids: {pid: {"boot": "fixture-boot", "pid": pid, "birth": birth} for pid in pids},
    )

    def availability():
        return domain.get("local", "test-team")["members"]["codex"]["availability"]

    assert availability()["status"] == "unknown"
    await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "unknown"  # Widget alone proves no process generation.
    birth = "100"
    _, endpoint = http_bridge
    async with MCPClientPool() as pool:
        await pool.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        handle = {"pane_id": binding.pane_id, "expected_pid": binding.expected_pid}
        result = await pool.call("local", "session_read", handle)
        assert result.structuredContent["input_readiness"]["ready"] is True
        assert availability()["status"] == "unknown"
        assert handoffs.recorded_generations(binding, "codex") is None  # No read-path bootstrap.

        before = handoffs.fresh_pair(binding)
        handoffs._store_generation("codex", binding, before, "exact_match_bootstrap")
        app = operator_application(bridge)

        async def console_rpc(tool, arguments):
            return (await pool.call("local", tool, arguments)).structuredContent

        monkeypatch.setattr(app.control, "rpc", console_rpc)
        key = "receiver-readiness-fixture-" + "a" * 40
        headers = {"Origin": ORIGIN, "Authorization": "Bearer " + signed_token(key, "session")}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=ApprovalConsole(app, key)), base_url=ORIGIN
        ) as client:
            response = await client.post("/api/control/terminal/read", json=handle, headers=headers)
            assert response.status_code == 200 and response.json()["input_readiness"]["ready"]
            response = await client.get("/api/team/test-team", headers=headers)
            evidence = response.json()["members"]["codex"]["availability"]
        team = await pool.call("local", "team_get", {"team_id": "test-team"})
        assert team.structuredContent["members"]["codex"]["availability"] == evidence
        assert evidence["status"] == "reachable_when_checked"
        assert evidence["receiver_observed_at"] > 0 and not evidence["usable_for_input"]
        assert handoffs.observed_ready_at("grok", binding) is None
        assert terminal.read.await_count == 3, "Team reads may not probe the terminal"

        observed = await pool.call("local", "session_catalog", {"transport": "terminal_app"})
        assert observed.structuredContent["catalog_status"] == "complete"
        assert availability()["status"] == "unknown"  # Catalog PIDs do not prove a generation.

    await handoffs.check_target("codex", "codex", binding, ready=True)
    changed = binding.model_copy(update={"ready_pattern": "changed-profile"})
    domain.config.visible_handoffs.bindings["codex"] = changed
    assert availability()["status"] == "unavailable"
    domain.config.visible_handoffs.bindings["codex"] = binding
    assert availability()["status"] == "unknown"

    await handoffs.check_target("codex", "codex", binding, ready=True)
    _, matches = bridge.sessions._catalog_bindings["terminal_app"]
    bridge.sessions._catalog_bindings["terminal_app"] = (time.monotonic() - 31, matches)
    assert availability()["catalog_status"] == "stale"

    await handoffs.check_target("codex", "codex", binding, ready=True)
    terminal.last_catalog_incomplete = True
    await bridge.sessions.catalog("codex", transport="terminal_app")
    assert availability()["status"] == "unknown"
    assert availability()["catalog_status"] == "incomplete"
    terminal.last_catalog_incomplete = False
    await bridge.sessions.catalog("codex", transport="terminal_app")
    assert availability()["status"] == "unknown"  # Mere identity matching gives no readiness.

    await handoffs.check_target("codex", "codex", binding, ready=True)
    now = time.time()
    domain.store.db.execute(
        "INSERT INTO visible_handoffs(id,principal,target,request_hash,binding,message_id,state,"
        "created,updated,evidence) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            "active-handoff",
            "local",
            "codex",
            "request",
            canonical(binding.model_dump()),
            "fixture-message",
            "unknown",
            now - 60,
            now - 60,
            "{}",
        ),
    )
    assert availability()["status"] == "unknown"
    released = {
        "prompt_format": "body_only_v1",
        "return_sent": True,
        "reason": "body_only_target_ready",
        "input_reservation_released": True,
        "target_readiness": "verified_ready_before_new_input",
    }
    domain.store.db.execute(
        "UPDATE visible_handoffs SET evidence=? WHERE id='active-handoff'",
        (canonical(released),),
    )
    await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "unknown"  # A release requires its send event.
    domain.store.db.execute(
        "INSERT INTO visible_handoff_events(id,at,state,evidence) VALUES(?,?,'sent',?)",
        (
            "active-handoff",
            now - 60,
            canonical(
                {
                    "prompt_format": "body_only_v1",
                    "return_sent": True,
                    "input_field_cleared": True,
                }
            ),
        ),
    )
    await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "reachable_when_checked"

    async def finish_during_the_read(_pane):
        domain.store.db.execute(
            "UPDATE visible_handoffs SET state='completed',updated=? WHERE id='active-handoff'",
            (time.time(),),
        )
        return "› "

    terminal.read.side_effect = finish_during_the_read
    await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "unknown"

    domain.store.db.execute("DELETE FROM visible_handoff_events WHERE id='active-handoff'")
    domain.store.db.execute("DELETE FROM visible_handoffs WHERE id='active-handoff'")
    assert availability()["status"] == "unknown"

    async def replace_after_catalog(_pane):
        nonlocal birth
        birth = "200"
        return "› "

    terminal.read.side_effect = replace_after_catalog
    await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "unknown"  # Replacement during the async read.
    terminal.read.side_effect = None
    birth = "200"
    with pytest.raises(BridgeError, match="different kernel process generation"):
        await handoffs.check_target("codex", "codex", binding, ready=True)
    assert availability()["status"] == "unknown"


def test_maintenance_drains_only_sealed_existing_team_work(domain):
    shared = domain.delegate("local", work())
    now = time.time()
    domain.store.db.execute(
        "INSERT INTO activation_runs VALUES('maintenance','draining',?,?,?,NULL)", (now, now, "{}")
    )
    with pytest.raises(BridgeError) as error:
        domain.delegate("local", work(idempotency_key="new-work"))
    assert error.value.code == "service_maintenance"
    claimed = domain.claim(shared["id"])
    root = domain.config.principals["codex"].roots[0]
    request = TaskRequest(
        task_id=claimed["core_task_id"],
        idempotency_key=claimed["core_task_id"],
        operation="agent.execute",
        arguments={"agent": "codex", "prompt": "existing work", "cwd": root},
    )
    domain.seal_request(shared["id"], request)
    wrong = request.model_copy(
        update={"arguments": {**request.arguments, "prompt": "different work"}}
    )
    with pytest.raises(BridgeError) as error:
        domain.bridge.prepare("codex", wrong)
    assert error.value.code == "service_maintenance"
    task = domain.bridge.prepare("codex", request)
    domain.bind_task(shared["id"], task)
    accepted = domain.store.claim("existing-team-worker", 30)
    assert accepted["id"] == request.task_id
    domain.store.assert_accepting(continuation_id=request.task_id, owned_execution=True)


def message(**changes):
    return TeamMessageSend(
        **{
            "team_id": "test-team",
            "recipient": "grok",
            "body": "Shared question",
            "kind": "question",
            "idempotency_key": "message",
            **changes,
        }
    )


def role(domain, member, selected, *, principal="local", active=True, key=None):
    return domain.set_role(
        principal,
        TeamRoleSet(
            team_id="test-team",
            member=member,
            role=selected,
            active=active,
            expected_revision=domain.get(principal, "test-team")["revision"],
            idempotency_key=key or f"{member}-{selected}-{active}",
        ),
    )


def core(domain, claimed, state="completed", **changes):
    value = {
        "id": claimed["core_task_id"],
        "principal": claimed["assignee"],
        "operation": "agent.execute",
        "state": state,
        "args": {
            "agent": claimed["assignee"],
            "cwd": domain.config.team.workers[claimed["assignee"]].cwd,
            "timeout": 90,
            "prompt": "PRIVATE TASK ARGS",
        },
        "evidence": {"kind": "turn.completed", "session_id": "native-session"},
        "result": {"final_message": "Actual shared result", "private": "DO NOT COPY"},
        "started": 1.0,
        "finished": 2.0 if state == "completed" else None,
    }
    request = TaskRequest(
        task_id=value["id"],
        idempotency_key="test-" + value["id"],
        operation="agent.execute",
        arguments=value["args"],
    )
    domain.seal_request(claimed["id"], request)
    with domain.store.transaction():
        domain.store.db.execute(
            "INSERT OR IGNORE INTO tasks(id,principal,idem,request_hash,operation,args,state,"
            "created,updated) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                value["id"],
                claimed["assignee"],
                request.idempotency_key,
                digest(request.model_dump()),
                "agent.execute",
                canonical(value["args"]),
                state,
                1,
                2,
            ),
        )
    return {**value, **changes}


def test_create_is_persistent_idempotent_and_does_not_change_store_schema(domain, bridge, config):
    original = domain.get("local", "test-team")
    assert original["owner"] == "local" and original["coordinator"] == "chatgpt"
    assert original["members"]["chatgpt"]["execution"] == "manual"
    assert domain.create("local", create())["created"] == original["created"]
    with pytest.raises(BridgeError, match="different"):
        domain.create("local", create(name="Conflict"))
    reopened = Bridge(config)
    try:
        manager = TeamManager(reopened)
        assert manager.get("grok", "test-team") == original
        assert reopened.store.db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
    finally:
        reopened.store.close()
    assert verify(bridge.store)["valid"]


def test_creation_requires_roster_and_does_not_allow_multiple_coordinators(domain):
    with pytest.raises(BridgeError, match="participation roster"):
        domain.create(
            "local", create(team_id="other", members={"outsider": "worker"}, coordinator="outsider")
        )
    with pytest.raises(BridgeError, match="exactly one"):
        domain.create(
            "local",
            create(team_id="other", members={"codex": "coordinator", "chatgpt": "coordinator"}),
        )
    domain.config.team.max_teams = 1
    with pytest.raises(BridgeError, match="archive"):
        domain.create("local", create(team_id="other", idempotency_key="other"))


def test_owner_immutable_and_coordinator_switch_is_atomic(domain):
    changed = role(domain, "grok", "coordinator")
    assert changed["coordinator"] == "grok" and changed["owner"] == "local"
    assert changed["members"]["chatgpt"]["role"] == "worker"
    assert sum(m["active"] and m["role"] == "coordinator" for m in changed["members"].values()) == 1
    with pytest.raises(BridgeError, match="owner or coordinator"):
        role(domain, "codex", "reviewer", principal="chatgpt")
    role(domain, "codex", "reviewer", principal="grok")
    with pytest.raises(BridgeError, match="different coordinator"):
        role(domain, "grok", "worker")
    with pytest.raises(BridgeError, match="immutable owner"):
        role(domain, "local", "worker", active=False)
    role(domain, "grok", "coordinator", principal="local", key="owner-retains-control")


def test_role_cas_and_idempotency(domain):
    request = TeamRoleSet(
        team_id="test-team",
        member="codex",
        role="reviewer",
        expected_revision=1,
        idempotency_key="reviewer",
    )
    assert domain.set_role("local", request)["revision"] == 2
    assert domain.set_role("local", request)["revision"] == 2
    with pytest.raises(BridgeError, match="roles changed"):
        domain.set_role("local", request.model_copy(update={"idempotency_key": "stale"}))
    with pytest.raises(BridgeError, match="different"):
        domain.set_role("local", request.model_copy(update={"role": "observer"}))


def test_coordinator_can_replay_exact_role_handoff_after_self_demotion(domain):
    request = TeamRoleSet(
        team_id="test-team",
        member="grok",
        role="coordinator",
        expected_revision=1,
        idempotency_key="coordinator-handoff-response-lost",
    )
    first = domain.set_role("chatgpt", request)
    assert first["coordinator"] == "grok"
    assert first["members"]["chatgpt"]["role"] == "worker"
    assert first["revision"] == 2

    event_count = domain.store.db.execute(
        "SELECT count(*) FROM team_events WHERE kind='team.role_changed'"
    ).fetchone()[0]
    replay = domain.set_role("chatgpt", request)
    assert replay["coordinator"] == "grok"
    assert replay["revision"] == 2
    assert (
        domain.store.db.execute(
            "SELECT count(*) FROM team_events WHERE kind='team.role_changed'"
        ).fetchone()[0]
        == event_count
    )

    # The receipt is actor- and request-bound: another member cannot use the
    # original actor's key to retrieve or repeat the role operation.
    with pytest.raises(BridgeError, match="owner or coordinator"):
        domain.set_role("codex", request)
    with pytest.raises(BridgeError, match="different") as conflict:
        domain.set_role("chatgpt", request.model_copy(update={"role": "reviewer"}))
    assert conflict.value.code == "idempotency_conflict"

    # A stored write receipt does not bypass a subsequently revoked read grant.
    domain.config.principals["chatgpt"].capabilities = [
        capability
        for capability in domain.config.principals["chatgpt"].capabilities
        if capability != "team.read"
    ]
    with pytest.raises(BridgeError) as denied:
        domain.set_role("chatgpt", request)
    assert denied.value.code == "forbidden"
    assert "members" not in str(denied.value)
    assert domain.get("local", "test-team")["revision"] == 2


def test_observers_read_only_and_revoked_members_cannot_read(domain):
    item = domain.delegate("codex", work(assignee="grok"))
    assert domain.work_get("observer", "test-team", item["id"])["body"]
    for operation in (
        lambda: domain.send("observer", message()),
        lambda: domain.delegate("observer", work(idempotency_key="observe")),
        lambda: domain.delegate("codex", work(assignee="observer")),
        lambda: domain.send("codex", message(recipient="observer")),
    ):
        with pytest.raises(BridgeError, match="Observers"):
            operation()
    role(domain, "grok", "worker", active=False)
    for operation in (
        lambda: domain.get("grok", "test-team"),
        lambda: domain.work_get("grok", "test-team", item["id"]),
        lambda: domain.messages("grok", "test-team"),
        lambda: domain.events("grok", "test-team"),
    ):
        with pytest.raises(BridgeError, match="not found"):
            operation()
    assert not domain.list("grok")["teams"]


def test_foreign_team_and_private_tasks_remain_invisible(domain, bridge):
    item = domain.delegate("codex", work())
    for operation in (
        lambda: domain.work_get("outsider", "test-team", item["id"]),
        lambda: domain.messages("outsider", "test-team"),
        lambda: domain.events("outsider", "test-team"),
        lambda: domain.ack("outsider", "test-team", "guess"),
    ):
        with pytest.raises(BridgeError, match="not found"):
            operation()
    claimed = domain.claim(item["id"])
    observed = domain.bind_task(item["id"], core(domain, claimed))
    assert "PRIVATE TASK ARGS" not in json.dumps(observed)
    assert "DO NOT COPY" not in json.dumps(observed)
    assert "args" not in observed
    with pytest.raises(BridgeError, match="Task not found"):
        bridge.store.get(claimed["core_task_id"], "grok")


def test_shared_messages_order_idempotency_real_recipient_ack_and_no_auto_jobs(domain, bridge):
    first = domain.send("codex", message())
    assert first["sender"] == "codex" and first["acknowledged"] is None
    assert domain.send("codex", message())["id"] == first["id"]
    with pytest.raises(BridgeError, match="different"):
        domain.send("codex", message(body="Different"))
    assert domain.messages("chatgpt", "test-team")["messages"][0]["acknowledged"] is None
    with pytest.raises(BridgeError, match="Incoming"):
        domain.ack("codex", "test-team", first["id"])
    acknowledged = domain.ack("grok", "test-team", first["id"])
    assert (
        acknowledged["acknowledged"] == domain.ack("grok", "test-team", first["id"])["acknowledged"]
    )
    reply = domain.send(
        "grok",
        message(recipient="codex", kind="answer", reply_to=first["id"], idempotency_key="reply"),
    )
    assert reply["seq"] > first["seq"]
    assert domain.messages("observer", "test-team", after=first["seq"])["messages"] == [reply]
    assert not domain.pending()
    assert bridge.store.db.execute("SELECT count(*) FROM message_jobs").fetchone()[0] == 0
    assert verify(bridge.store)["valid"]
    audit = " ".join(row[0] for row in bridge.store.db.execute("SELECT metadata FROM audit"))
    assert "Shared question" not in audit and "Actual shared result" not in audit


def test_messages_and_work_utf8_bounds_apply_before_insertion(domain):
    domain.config.team.max_body_bytes = 256
    for operation in (
        lambda: domain.send("codex", message(body="😀" * 100)),
        lambda: domain.delegate("codex", work(body="😀" * 100)),
    ):
        with pytest.raises(BridgeError, match="byte limit"):
            operation()
    domain.config.team.max_pending_per_member = 1
    domain.send("codex", message())
    inbox = domain.send("codex", message(idempotency_key="second"))
    assert "limit_notes" not in inbox
    assert len(domain.messages("local", "test-team")["messages"]) == 2
    domain.delegate("codex", work(assignee="grok"))
    queued = domain.delegate("codex", work(assignee="grok", idempotency_key="second"))
    assert queued["state"] == "queued"
    assert queued["evidence"]["limit_notes"] == ["team_queue_full"]
    assert len(domain.work_list("local", "test-team")["work"]) == 2


def test_full_message_and_work_archives_are_accepted_and_noted(domain):
    domain.config.team.max_messages = 1
    domain.config.team.max_total_work = 1
    domain.send("codex", message())
    stored = domain.send("codex", message(idempotency_key="second"))
    assert stored["limit_notes"] == ["message_store_full"]
    assert len(domain.messages("local", "test-team")["messages"]) == 2
    domain.delegate("codex", work(assignee="grok"))
    archived = domain.delegate("codex", work(assignee="grok", idempotency_key="second"))
    assert archived["state"] == "queued"
    assert archived["evidence"]["limit_notes"] == ["team_store_full"]
    assert len(domain.work_list("local", "test-team")["work"]) == 2


def test_manual_chatgpt_receipt_is_not_execution_and_completion_is_assignee_report(domain):
    item = domain.delegate("codex", work(assignee="chatgpt"))
    assert item["state"] == "queued_manual" and not domain.pending()
    claim = TeamWorkClaim(team_id="test-team", work_id=item["id"], idempotency_key="receipt")
    with pytest.raises(BridgeError, match="manual assignee"):
        domain.work_claim("grok", claim)
    accepted = domain.work_claim("chatgpt", claim)
    assert accepted["state"] == "accepted_manual" and accepted["started"] is None
    assert domain.work_claim("chatgpt", claim) == accepted
    complete = TeamWorkComplete(
        team_id="test-team", work_id=item["id"], result="Manual answer", idempotency_key="complete"
    )
    done = domain.work_complete("chatgpt", complete)
    assert done["state"] == "completed" and done["evidence"]["kind"] == "assignee_report"
    assert done["evidence"]["project_completion_verified"] is False
    assert domain.work_complete("chatgpt", complete) == done


def test_automatic_work_cannot_be_falsely_completed_by_public_manual_tool(domain):
    item = domain.delegate("grok", work())
    with pytest.raises(BridgeError, match="external assignee"):
        domain.work_complete(
            "codex",
            TeamWorkComplete(
                team_id="test-team", work_id=item["id"], result="fake", idempotency_key="fake"
            ),
        )


def test_parent_lineage_root_budget_depth_and_actual_assignee(domain):
    root = domain.delegate("grok", work())
    child = domain.delegate(
        "codex", work(assignee="grok", parent_id=root["id"], idempotency_key="child")
    )
    assert child["root_id"] == root["id"] and child["depth"] == 1
    with pytest.raises(BridgeError, match="actual assignee"):
        domain.delegate("chatgpt", work(parent_id=root["id"], idempotency_key="fake-parent"))
    domain.config.team.max_hops = 1
    with pytest.raises(BridgeError, match="depth"):
        domain.delegate("grok", work(parent_id=child["id"], idempotency_key="too-deep"))
    domain.config.team.max_hops = 6
    domain.config.team.max_work_per_root = 2
    with pytest.raises(BridgeError, match="budget"):
        domain.delegate("grok", work(parent_id=child["id"], idempotency_key="renamed"))
    assert (
        domain.delegate(
            "codex", work(assignee="grok", parent_id=root["id"], idempotency_key="child")
        )["id"]
        == child["id"]
    )


def test_claim_persists_once_before_execution_and_restart_does_not_queue_again(domain, config):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    assert claimed["state"] == "dispatching" and claimed["core_task_id"] == "team-" + item["id"]
    assert claimed["started"] is not None
    assert domain.claim(item["id"]) is None and not domain.pending()
    reopened = Bridge(config)
    try:
        manager = TeamManager(reopened)
        assert not manager.pending()
        assert manager.inflight()[0]["core_task_id"] == claimed["core_task_id"]
        manager.fail(item["id"], "unknown", "core_task_missing", {"reason": "restart"})
        assert not manager.inflight() and not manager.pending()
        assert manager.claim(item["id"]) is None
    finally:
        reopened.store.close()


def test_dispatched_start_stamp_survives_observation_and_refines_with_evidence(domain):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    blind = core(domain, claimed, state="accepted", started=None)
    domain.bind_task(item["id"], blind)
    row = domain.store.db.execute(
        "SELECT started FROM team_work WHERE id=?", (item["id"],)
    ).fetchone()
    assert row["started"] == claimed["started"]
    refined = core(domain, claimed, state="running", started=claimed["started"] + 5)
    domain.bind_task(item["id"], refined)
    row = domain.store.db.execute(
        "SELECT started FROM team_work WHERE id=?", (item["id"],)
    ).fetchone()
    assert row["started"] == claimed["started"] + 5
    domain.bind_task(item["id"], blind)
    row = domain.store.db.execute(
        "SELECT started FROM team_work WHERE id=?", (item["id"],)
    ).fetchone()
    assert row["started"] == claimed["started"] + 5


def test_claim_revalidates_roles_and_permissions_and_notes_the_hourly_count(domain):
    item = domain.delegate("grok", work())
    role(domain, "codex", "observer")
    assert domain.claim(item["id"]) is None
    assert domain.work_get("local", "test-team", item["id"])["state"] == "blocked"
    role(domain, "codex", "worker", key="regrant")
    domain.config.team.max_runs_per_hour = 1
    first = domain.delegate("grok", work(idempotency_key="first"))
    second = domain.delegate("grok", work(idempotency_key="second"))
    assert domain.claim(first["id"])
    # Crossing the hourly count is only noted: work is never blocked by KiraBridge's own limit.
    assert domain.claim(second["id"])


def test_running_task_scope_revalidation_blocks_role_and_roster_escalation(domain):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    native = core(domain, claimed, "accepted")
    domain.authorize_execution(native)
    for changed in (
        {"principal": "grok"},
        {"args": {**native["args"], "agent": "grok"}},
        {"args": {**native["args"], "cwd": "/"}},
        {"args": {**native["args"], "local_tools": True}},
    ):
        with pytest.raises(BridgeError, match="fixed worker scope"):
            domain.authorize_execution({**native, **changed})
    domain.authorize_execution({"id": "ordinary-private-task", "principal": "outsider"})
    role(domain, "codex", "observer")
    with pytest.raises(BridgeError, match="Observers"):
        domain.authorize_execution(native)


def test_completed_turn_processing_and_finish_preserve_actions_without_poll_audit_flood(
    domain, bridge
):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    native = core(domain, claimed)
    observed = domain.bind_task(item["id"], native)
    assert observed["state"] == "processing_result" and observed["finished"] is None
    count = bridge.store.db.execute("SELECT count(*) FROM audit").fetchone()[0]
    assert domain.bind_task(item["id"], native) == observed
    assert bridge.store.db.execute("SELECT count(*) FROM audit").fetchone()[0] == count
    done = domain.finish(
        item["id"],
        "Processed result",
        {
            "actions": [{"type": "task", "id": "child-id", "error_code": None}],
            "api_key": "NEVER COPY",
        },
    )
    assert done["state"] == "completed" and done["evidence"]["actions"][0]["id"] == "child-id"
    assert "api_key" not in done["evidence"]
    assert done["evidence"]["completion_scope"] == "agent_turn"
    assert domain.finish(item["id"], "Processed result", {}) == done
    assert not domain.inflight()


@pytest.mark.parametrize(
    ("next_coordinator", "sender_role", "recipient"),
    [("grok", "worker", "grok"), ("codex", "coordinator", "chatgpt")],
)
def test_completion_route_uses_finish_revision_and_survives_replay(
    domain, next_coordinator, sender_role, recipient
):
    item = domain.delegate("local", work())
    native = core(domain, domain.claim(item["id"]))
    domain.bind_task(item["id"], native)
    revision = role(domain, next_coordinator, "coordinator")["revision"]
    done = domain.finish(item["id"], "Fixture result", {})
    role(domain, "local", "coordinator")
    assert domain.finish(item["id"], "Fixture result", {}) == done

    events = domain.events("local", "test-team")["events"]
    finished = [event for event in events if event["kind"] == "team.work_completed"]
    assert len(finished) == 1
    assert finished[0]["object_id"] == item["id"]
    assert finished[0]["principal"] == "codex"
    assert finished[0]["metadata"]["completion_report_intent"] == {
        "schema": "kirabridge.team.completion-report-intent.v1",
        "channel": "team",
        "team_revision": revision,
        "role": sender_role,
        "recipient": recipient,
    }
    assert domain.messages("local", "test-team")["messages"] == []


@pytest.mark.parametrize("route", ["self", "missing", "ambiguous"])
def test_manual_completion_skips_unusable_report_route(domain, route):
    if route != "self":
        role(domain, "local", "coordinator")
    item = domain.delegate("codex", work(assignee="local" if route != "self" else "chatgpt"))
    if route == "missing":
        role(domain, "chatgpt", "worker", active=False)
    if route == "ambiguous":
        domain.store.db.execute(
            "UPDATE team_members SET role='coordinator' WHERE team_id=? AND principal=?",
            ("test-team", "grok"),
        )
    request = TeamWorkComplete(
        team_id="test-team", work_id=item["id"], result="Done", idempotency_key="manual-report"
    )
    assert domain.work_complete(item["assignee"], request)["state"] == "completed"
    events = domain.events("local", "test-team")["events"]
    finished = [event for event in events if event["kind"] == "team.work_completed"]
    assert len(finished) == 1
    assert "completion_report_intent" not in finished[0]["metadata"]


def test_manual_completion_route_rolls_back_with_completion_event(domain, monkeypatch):
    item = domain.delegate("codex", work(assignee="local"))
    request = TeamWorkComplete(
        team_id="test-team", work_id=item["id"], result="Done", idempotency_key="manual-report"
    )
    event = domain._event

    def fail_after_event(*args, **kwargs):
        event(*args, **kwargs)
        raise RuntimeError("fixture failure after writing the event")

    with monkeypatch.context() as patch:
        patch.setattr(domain, "_event", fail_after_event)
        with pytest.raises(RuntimeError, match="fixture failure"):
            domain.work_complete("local", request)
    assert domain.work_get("local", "test-team", item["id"])["state"] == "queued_manual"
    assert not any(
        e["kind"] == "team.work_completed" for e in domain.events("local", "test-team")["events"]
    )
    done = domain.work_complete("local", request)
    assert domain.work_complete("local", request) == done
    metadata = [
        e["metadata"]
        for e in domain.events("local", "test-team")["events"]
        if e["kind"] == "team.work_completed"
    ]
    assert len(metadata) == 1
    assert metadata[0]["completion_report_intent"]["recipient"] == "chatgpt"


def test_native_mismatched_identity_is_rejected_and_raw_errors_not_shared(domain):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    with pytest.raises(BridgeError, match="identity"):
        domain.bind_task(item["id"], core(domain, claimed, principal="grok"))
    failed = domain.bind_task(
        item["id"],
        core(
            domain,
            claimed,
            "failed",
            error={"code": "provider_auth", "message": "SUPER SECRET RAW PROVIDER ERROR"},
        ),
    )
    assert failed["error"] == "provider_auth"
    assert "SUPER SECRET" not in json.dumps(failed)


@pytest.mark.parametrize("target", ["create", "send", "delegate", "role"])
def test_manual_authorization_cannot_be_laundered_through_automatic_assignee(domain, target):
    domain.config.principals["local"].approval_mode = "manual"
    operation = {
        "create": lambda: domain.create("local", create(team_id="manual")),
        "send": lambda: domain.send("local", message()),
        "delegate": lambda: domain.delegate("local", work()),
        "role": lambda: role(domain, "codex", "reviewer"),
    }[target]
    with pytest.raises(BridgeError, match="automatic authorization"):
        operation()


def test_explicit_full_team_permissions_override_legacy_manual_without_granting_access(domain):
    for level in ("ask", "medium"):
        domain.config.principals["local"].permission_level = level
        with pytest.raises(BridgeError) as error:
            domain.delegate("local", work(idempotency_key="nonautomatic-" + level))
        assert error.value.code == "approval_required"
    for name in ("local", "codex"):
        domain.config.principals[name].permission_level = "full"
        domain.config.principals[name].approval_mode = "manual"
    shared = domain.delegate("local", work(idempotency_key="effective-full"))
    assert domain.claim(shared["id"])
    domain.config.principals["codex"].agents = []
    blocked = domain.delegate("local", work(idempotency_key="missing-agent"))
    assert domain.claim(blocked["id"]) is None
    assert domain.work_get("local", "test-team", blocked["id"])["error"] == "team_worker_denied"
    domain.config.principals["local"].capabilities.remove("team.write")
    with pytest.raises(BridgeError) as error:
        domain.delegate("local", work(idempotency_key="missing-capability"))
    assert error.value.code == "forbidden"


def test_disabled_calls_are_denied_but_private_tasks_remain_unaffected(domain):
    domain.config.team.enabled = False
    with pytest.raises(BridgeError, match="disabled"):
        domain.list("local")
    assert not domain.pending()
    domain.authorize_execution({"id": "ordinary-private-task"})


def test_strict_inputs_forbid_identity_and_shell_fields():
    with pytest.raises(ValidationError):
        TeamMessageSend(**message().model_dump(), sender="chatgpt")
    with pytest.raises(ValidationError):
        TeamWorkCreate(**work().model_dump(), shell="rm -rf /")
    with pytest.raises(ValidationError):
        TeamRoleSet(
            team_id="t",
            member="grok",
            role="coordinator",
            expected_revision=True,
            idempotency_key="bool-revision",
        )


def test_concurrent_claim_is_exactly_once(domain, config):
    item = domain.delegate("grok", work())

    def claim_one(_):
        bridge = Bridge(config)
        try:
            return TeamManager(bridge).claim(item["id"])
        finally:
            bridge.store.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(claim_one, range(2)))
    assert sum(value is not None for value in results) == 1


def test_concurrent_identical_team_send_delivers_exactly_once(domain, config):
    # Several processes racing on the same idempotency key (e.g. a retried client
    # request) must produce exactly one team_messages row, never a duplicate delivery.
    def send_one(_):
        bridge = Bridge(config)
        try:
            return TeamManager(bridge).send("codex", message(idempotency_key="race"))
        finally:
            bridge.store.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(send_one, range(4)))
    ids = {result["id"] for result in results}
    assert len(ids) == 1
    assert (
        domain.store.db.execute(
            "SELECT count(*) FROM team_messages WHERE id=?", (next(iter(ids)),)
        ).fetchone()[0]
        == 1
    )
    assert (
        domain.store.db.execute(
            "SELECT count(*) FROM team_messages WHERE sender='codex' AND recipient='grok'"
        ).fetchone()[0]
        == 1
    )


def test_concurrent_distinct_team_sends_are_not_lost(domain, config):
    # Distinct, explicitly addressed concurrent sends must all land; none may be
    # dropped by the write path under contention.
    def send_one(index):
        bridge = Bridge(config)
        try:
            return TeamManager(bridge).send("codex", message(idempotency_key=f"distinct-{index}"))
        finally:
            bridge.store.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(send_one, range(8)))
    ids = {result["id"] for result in results}
    assert len(ids) == 8
    assert (
        domain.store.db.execute(
            "SELECT count(*) FROM team_messages WHERE sender='codex' AND recipient='grok'"
        ).fetchone()[0]
        == 8
    )


def test_task_request_is_sealed_before_submission_and_cannot_be_replaced(domain):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    native = core(domain, claimed, "accepted")
    domain.authorize_execution(native)
    request = TaskRequest(
        task_id=native["id"],
        idempotency_key="hijacked",
        operation="agent.execute",
        arguments=native["args"],
    )
    with pytest.raises(BridgeError, match="already sealed"):
        domain.seal_request(item["id"], request)
    domain.store.db.execute("UPDATE tasks SET request_hash='attacker' WHERE id=?", (native["id"],))
    with pytest.raises(BridgeError, match="sealed request"):
        domain.authorize_execution(native)
    with pytest.raises(BridgeError, match="sealed request"):
        domain.bind_task(item["id"], native)
    assert "core_request_hash" not in domain.work_get("grok", "test-team", item["id"])


def test_unsealed_task_and_team_only_worker_cannot_bypass_domain(domain):
    item = domain.delegate("grok", work())
    claimed = domain.claim(item["id"])
    worker = domain.config.team.workers["codex"]
    native = {
        "id": claimed["core_task_id"],
        "principal": "codex",
        "operation": "agent.execute",
        "args": {"agent": "codex", "cwd": worker.cwd, "timeout": worker.timeout},
    }
    with pytest.raises(BridgeError, match="sealed request"):
        domain.authorize_execution(native)
    domain.config.principals["codex"].team_only_execution = True
    with pytest.raises(BridgeError, match="sealed team tasks"):
        domain.authorize_execution({**native, "id": "unrelated-direct-task"})
    domain.config.principals["codex"].team_only_execution = False
    domain.authorize_execution({**native, "id": "unrelated-direct-task"})


def test_roster_and_manual_authorization_revocation_are_rechecked_before_dispatch(domain):
    first = domain.delegate("grok", work())
    domain.config.principals["grok"].approval_mode = "manual"
    assert domain.claim(first["id"]) is None
    assert domain.work_get("local", "test-team", first["id"])["error"] == "approval_required"
    domain.config.principals["grok"].approval_mode = "automatic"
    second = domain.delegate("grok", work(idempotency_key="second"))
    domain.config.team.workers.pop("grok")
    assert domain.claim(second["id"]) is None
    with pytest.raises(BridgeError, match="not found"):
        domain.get("grok", "test-team")


def test_context_selects_recent_results_and_history_only_with_byte_bound(domain):
    recent_work = []
    for index in range(21):
        item = domain.delegate(
            "codex", work(assignee="chatgpt", idempotency_key=f"context-{index}")
        )
        domain.work_complete(
            "chatgpt",
            TeamWorkComplete(
                team_id="test-team",
                work_id=item["id"],
                result=f"RESULT-{index}: " + "😀" * 1200,
                idempotency_key=f"complete-{index}",
            ),
        )
        recent_work.append(item)
    own_pending = [
        domain.send(
            "grok",
            message(recipient="codex", body="\x00" * 3000, idempotency_key=f"old-own-{index}"),
        )
        for index in range(18)
    ]
    latest = [
        domain.send("codex", message(body="ä" * 3000, idempotency_key=f"latest-{index}"))
        for index in range(16)
    ]
    audit_before = domain.store.db.execute("SELECT count(*) FROM audit").fetchone()[0]
    context = domain.context("codex", "test-team")
    assert len(canonical(context).encode("utf-8")) <= 32768
    assert context["truncated"]
    assert [item["id"] for item in context["work"]] == [
        item["id"] for item in reversed(recent_work[-16:])
    ]
    assert context["work"][0]["result"].startswith("RESULT-20:")
    assert [item["id"] for item in context["messages"]] == [item["id"] for item in reversed(latest)]
    assert not {m["id"] for m in own_pending}.intersection(m["id"] for m in context["messages"])
    assert all(item["acknowledged"] is None for item in context["messages"])
    assert all(len(item["body"].encode("utf-8")) <= 2048 for item in context["messages"])
    assert all(len(item["result"].encode("utf-8")) <= 2048 for item in context["work"])
    assert domain.store.db.execute("SELECT count(*) FROM audit").fetchone()[0] == audit_before
    assert len(domain.work_get("codex", "test-team", recent_work[-1]["id"])["result"]) > 1200
    with pytest.raises(BridgeError, match="not found"):
        domain.context("outsider", "test-team")
    domain.config.team.workers.pop("codex")
    with pytest.raises(BridgeError, match="not found"):
        domain.context("codex", "test-team")


def test_context_over_the_metadata_budget_is_returned_truncated(domain):
    kept = domain.send("grok", message(recipient="codex", body="keep-me", idempotency_key="kept"))
    huge = domain.send("grok", message(recipient="codex", body="drop-me", idempotency_key="huge"))
    domain.store.db.execute("UPDATE team_messages SET kind=? WHERE id=?", ("k" * 40000, huge["id"]))
    context = domain.context("codex", "test-team")
    assert context["truncated"] is True
    assert len(canonical(context).encode("utf-8")) <= 32768
    assert [item["id"] for item in context["messages"]] == [kept["id"]]
    assert context["messages"][0]["body"] == "keep-me"


def test_manual_receipt_has_claimed_timestamp_without_execution_or_automatic_approval(domain):
    item = domain.delegate("codex", work(assignee="chatgpt"))
    domain.config.principals["chatgpt"].approval_mode = "manual"
    request = TeamWorkClaim(
        team_id="test-team", work_id=item["id"], idempotency_key="manual-receipt"
    )
    accepted = domain.work_claim("chatgpt", request)
    assert accepted["claimed"] >= item["created"]
    assert accepted["started"] is None and accepted["core_task_id"] is None
    assert accepted["evidence"]["kind"] == "assignee_receipt"
    assert domain.work_claim("chatgpt", request)["claimed"] == accepted["claimed"]
    complete = domain.work_complete(
        "chatgpt",
        TeamWorkComplete(
            team_id="test-team",
            work_id=item["id"],
            result="External assignee report",
            idempotency_key="manual-complete",
        ),
    )
    assert complete["state"] == "completed" and complete["started"] is None
    assert complete["evidence"]["kind"] == "assignee_report"
    assert domain.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
    # A human receipt does not spend the automatic model-turn budget.
    domain.config.team.max_runs_per_hour = 1
    automatic = domain.delegate("codex", work(idempotency_key="after-human-receipt"))
    assert domain.claim(automatic["id"])


def completed_for_reprocess(domain):
    created = domain.delegate("grok", work())
    claimed = domain.claim(created["id"])
    text = 'NATIVE_ACTION_HEADER\n{"kirabridge_team":"1","result":"Native proof ä","actions":[]}'
    native = core(domain, claimed, result={"success": True, "text": text, "final_message": text})
    with domain.store.transaction():
        domain.store.db.execute(
            "UPDATE tasks SET result=?,evidence=?,started=?,finished=? WHERE id=?",
            (canonical(native["result"]), canonical(native["evidence"]), 1, 2, native["id"]),
        )
    observed = domain.bind_task(created["id"], native)
    expected_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert observed["evidence"]["core_result_sha256"] == expected_hash
    finished = domain.finish(created["id"], text, {"actions": [], "model_turn_completed": True})
    assert finished["evidence"]["core_result_sha256"] == expected_hash
    request = TeamWorkReprocess(
        team_id="test-team",
        work_id=created["id"],
        core_task_id=native["id"],
        expected_result_sha256=expected_hash,
        idempotency_key="reprocess-once",
    )
    return finished, native, request


@pytest.mark.parametrize("principal", ["local", "chatgpt"])
def test_owner_or_coordinator_can_reprocess_exact_existing_result_without_new_core_work(
    domain, principal
):
    previous, native, request = completed_for_reprocess(domain)
    before_tasks = [tuple(row) for row in domain.store.db.execute("SELECT * FROM tasks")]
    before_events = [tuple(row) for row in domain.store.db.execute("SELECT * FROM events")]
    reprocessed = domain.work_reprocess(principal, request)
    assert reprocessed["state"] == "processing_result" and reprocessed["finished"] is None
    assert reprocessed["started"] == previous["started"]
    assert reprocessed["core_task_id"] == previous["core_task_id"]
    assert reprocessed["result"] == previous["result"]
    assert reprocessed["evidence"]["core_result_sha256"] == request.expected_result_sha256
    assert domain.inflight()[0]["id"] == request.work_id
    assert not domain.pending()
    assert [tuple(row) for row in domain.store.db.execute("SELECT * FROM tasks")] == before_tasks
    assert [tuple(row) for row in domain.store.db.execute("SELECT * FROM events")] == before_events
    snapshot = dict(domain.store.db.execute("SELECT * FROM team_work_reprocess_history").fetchone())
    assert snapshot["previous_result"] == previous["result"]
    assert json.loads(snapshot["previous_evidence"]) == previous["evidence"]
    assert snapshot["previous_state"] == "completed"
    assert snapshot["previous_finished"] == previous["finished"]
    assert "PRIVATE TASK ARGS" not in json.dumps(snapshot)
    audit = " ".join(row[0] for row in domain.store.db.execute("SELECT metadata FROM audit"))
    assert "Native proof" not in audit and "PRIVATE TASK ARGS" not in audit
    assert domain.work_reprocess(principal, request) == reprocessed
    assert (
        dict(domain.store.db.execute("SELECT * FROM team_work_reprocess_history").fetchone())
        == snapshot
    )
    assert verify(domain.store)["valid"]
    domain.bind_task(request.work_id, native)
    domain.finish(
        request.work_id, "Processed result", {"actions": [{"type": "message", "id": "sent"}]}
    )
    events = domain.events("local", "test-team")["events"]
    finished = [event["metadata"] for event in events if event["kind"] == "team.work_completed"]
    assert len(finished) == 2
    assert "completion_report_intent" in finished[0]
    assert "completion_report_intent" not in finished[1]
    # Retrying the accepted request returns its current result, without replaying actions.
    assert domain.work_reprocess(principal, request)["result"] == "Processed result"
    assert (
        dict(domain.store.db.execute("SELECT * FROM team_work_reprocess_history").fetchone())
        == snapshot
    )


@pytest.mark.parametrize(
    "principal,code",
    [("codex", "team_role_denied"), ("observer", "team_role_denied"), ("outsider", "not_found")],
)
def test_reprocess_requires_owner_or_coordinator_and_current_membership(domain, principal, code):
    _, _, request = completed_for_reprocess(domain)
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess(principal, request)
    assert error.value.code == code
    assert (
        domain.store.db.execute("SELECT count(*) FROM team_work_reprocess_history").fetchone()[0]
        == 0
    )


@pytest.mark.parametrize(
    "change,code",
    [
        ("expected_hash", "team_result_conflict"),
        ("core_id", "team_task_conflict"),
        ("seal", "team_task_conflict"),
        ("native_unknown", "team_reprocess_denied"),
        ("native_failed", "team_reprocess_denied"),
        ("missing_success", "team_reprocess_denied"),
        ("missing_actions", "team_reprocess_denied"),
        ("prior_action", "team_reprocess_denied"),
        ("not_completed", "state_conflict"),
        ("assignee_identity", "team_task_conflict"),
    ],
)
def test_reprocess_rejects_changed_or_unproven_native_result_and_prior_actions(
    domain, change, code
):
    _, _, request = completed_for_reprocess(domain)
    if change == "expected_hash":
        request = request.model_copy(update={"expected_result_sha256": "0" * 64})
    elif change == "core_id":
        request = request.model_copy(update={"core_task_id": "another-core"})
    elif change == "seal":
        domain.store.db.execute("UPDATE tasks SET request_hash='changed'")
    elif change == "native_unknown":
        domain.store.db.execute("UPDATE tasks SET state='unknown'")
    elif change in {"native_failed", "missing_success"}:
        native = domain.store.get(request.core_task_id)["result"]
        if change == "missing_success":
            native.pop("success")
        else:
            native["success"] = False
        domain.store.db.execute("UPDATE tasks SET result=?", (canonical(native),))
    elif change in {"missing_actions", "prior_action"}:
        evidence = (
            {}
            if change == "missing_actions"
            else {"actions": [{"type": "message", "id": "already-sent"}]}
        )
        domain.store.db.execute("UPDATE team_work SET evidence=?", (canonical(evidence),))
    elif change == "not_completed":
        domain.store.db.execute("UPDATE team_work SET state='unknown'")
    elif change == "assignee_identity":
        domain.store.db.execute("UPDATE tasks SET principal='grok'")
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess("local", request)
    assert error.value.code == code
    assert (
        domain.store.db.execute("SELECT count(*) FROM team_work_reprocess_history").fetchone()[0]
        == 0
    )


def test_reprocess_idempotency_conflicts_and_second_distinct_request_cannot_reopen_again(domain):
    _, native, request = completed_for_reprocess(domain)
    domain.work_reprocess("local", request)
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess(
            "local", request.model_copy(update={"expected_result_sha256": "0" * 64})
        )
    assert error.value.code == "idempotency_conflict"
    domain.bind_task(request.work_id, native)
    domain.finish(request.work_id, "No actions", {"actions": []})
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess("local", request.model_copy(update={"idempotency_key": "different"}))
    assert error.value.code == "team_reprocess_conflict"
    assert domain.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 1
    assert (
        domain.store.db.execute("SELECT count(*) FROM team_work_reprocess_history").fetchone()[0]
        == 1
    )


def test_reprocess_rechecks_automatic_approval_and_assignee_roster(domain):
    _, _, request = completed_for_reprocess(domain)
    domain.config.principals["local"].approval_mode = "manual"
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess("local", request)
    assert error.value.code == "approval_required"
    domain.config.principals["local"].approval_mode = "automatic"
    domain.config.team.workers.pop("codex")
    with pytest.raises(BridgeError) as error:
        domain.work_reprocess("local", request)
    assert error.value.code == "team_member_denied"
    assert (
        domain.store.db.execute("SELECT count(*) FROM team_work_reprocess_history").fetchone()[0]
        == 0
    )


def session_request(**changes):
    return TeamSessionGet(**{"team_id": "test-team", "member": None, **changes})


def test_proven_worker_session_is_reused_only_for_managed_team_work(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    assert domain.resume_session(shared) is None
    idle = {"session_id": "codex-session-1", "adapter": "codex"}
    # A completed turn records an idle session.
    domain.record_session({**shared, "state": "completed"}, idle)
    read = domain.session("codex", session_request())
    assert read["session"]["session_id"] == "codex-session-1"
    assert read["session"]["agent"] == "codex"
    assert read["session"]["state"] == "idle"
    # The first follow-up reserves the idle session exclusively.
    assert domain.resume_session(shared) == "codex-session-1"
    assert domain.session("codex", session_request())["session"]["state"] == "active"
    # A reserved (active) session is never handed to a second follow-up.
    assert domain.resume_session(shared) is None
    # Non-managed execution scope never resumes.
    domain.record_session({**shared, "state": "completed"}, idle)
    domain.config.team.workers["codex"].execution_scope = "existing_visible_terminal"
    assert domain.resume_session(shared) is None
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    # A changed worker cwd never resumes a session recorded for another cwd.
    domain.record_session({**shared, "state": "completed"}, idle)
    domain.config.team.workers["codex"].cwd = "/tmp/other"
    assert domain.resume_session(shared) is None


def test_session_read_and_clear_are_role_scoped_and_idempotent(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    domain.record_session(shared, {"session_id": "codex-session-2"})
    with pytest.raises(BridgeError) as error:
        domain.session("observer", session_request(member="codex"))
    assert error.value.code == "team_role_denied"
    assert (
        domain.session("chatgpt", session_request(member="*"))["sessions"][0]["session_id"]
        == "codex-session-2"
    )
    first = domain.clear_session(
        "codex",
        TeamSessionClear(team_id="test-team", idempotency_key="clear-codex"),
    )
    assert first["cleared"] is True
    second = domain.clear_session(
        "codex",
        TeamSessionClear(team_id="test-team", idempotency_key="clear-codex"),
    )
    assert second == {"cleared": False, "idempotent": True, "member": "codex"}
    assert domain.session("codex", session_request())["session"] is None
    with pytest.raises(BridgeError) as error:
        domain.clear_session(
            "observer",
            TeamSessionClear(team_id="test-team", member="codex", idempotency_key="clear-other"),
        )
    assert error.value.code == "team_role_denied"


def test_resumed_session_identity_cannot_be_silently_replaced(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    domain.record_session(shared, {"session_id": "codex-session-3"})
    resumed = {**shared, "resume_session": "codex-session-3", "state": "dispatching"}
    domain.record_session(resumed, {"session_id": "different-session"})
    assert domain.session("codex", session_request())["session"]["session_id"] == "codex-session-3"
    completed = {**shared, "resume_session": None, "state": "completed"}
    domain.record_session(completed, {"session_id": "codex-session-4"})
    assert domain.session("codex", session_request())["session"]["session_id"] == "codex-session-4"
    assert domain.session("codex", session_request())["session"]["state"] == "idle"


def test_unknown_session_is_never_resumed(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    domain.record_session(
        {**shared, "state": "unknown"}, {"session_id": "codex-session-x", "adapter": "codex"}
    )
    assert domain.session("codex", session_request())["session"]["state"] == "unknown"
    assert domain.resume_session(shared) is None


def test_resume_rejects_a_changed_adapter(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    domain.record_session(
        {**shared, "state": "completed"}, {"session_id": "codex-session-1", "adapter": "codex"}
    )
    # The worker agent's adapter kind changes after the session was recorded.
    domain.config.agents["codex"] = AgentConfig(kind="grok_acp")
    assert domain.resume_session(shared) is None


def test_cleared_session_is_never_resurrected_by_a_running_turn(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    domain.record_session(
        {**shared, "state": "active"}, {"session_id": "codex-session-1", "adapter": "codex"}
    )
    domain.clear_session(
        "codex", TeamSessionClear(team_id="test-team", idempotency_key="clear-running")
    )
    assert domain.session("codex", session_request())["session"] is None
    # The still-running turn's completion must not resurrect the tombstone.
    domain.record_session(
        {**shared, "state": "completed"}, {"session_id": "codex-session-1", "adapter": "codex"}
    )
    assert domain.session("codex", session_request())["session"] is None


def test_recorded_session_cwd_is_the_proven_core_task_cwd(domain):
    import json as _json

    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work())
    task_id = "team-" + shared["id"]
    now = time.time()
    domain.store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,updated,"
        "attempt) VALUES(?,?,?,?,?,?,?,?,?,1)",
        (
            task_id,
            "codex",
            task_id,
            "fixture-request-hash",
            "agent.execute",
            _json.dumps(
                {"agent": "codex", "prompt": "fixture", "cwd": "/proven/core/cwd", "timeout": 2}
            ),
            "completed",
            now,
            now,
        ),
    )
    domain.record_session(
        {**shared, "state": "completed", "core_task_id": task_id},
        {"session_id": "codex-session-1", "adapter": "codex"},
    )
    assert domain._session_row("test-team", "codex")["cwd"] == "/proven/core/cwd"


def test_late_completion_callback_cannot_release_a_newer_reservation(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    w0 = domain.delegate("local", work(idempotency_key="w0"))
    domain.record_session({**w0, "state": "completed"}, {"session_id": "s1", "adapter": "codex"})
    assert domain.session("codex", session_request())["session"]["state"] == "idle"
    # A second work reserves the idle session (owner becomes w1).
    w1 = domain.delegate("local", work(idempotency_key="w1"))
    assert domain.resume_session(w1) == "s1"
    assert domain.session("codex", session_request())["session"]["state"] == "active"
    # A stale completion callback from w0 must not release w1's reservation.
    domain.record_session({**w0, "state": "completed"}, {"session_id": "s1", "adapter": "codex"})
    assert domain.session("codex", session_request())["session"]["state"] == "active"


def test_clear_before_first_record_fences_pre_clear_work(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    # Clear before any session row exists still creates a durable boundary.
    domain.clear_session(
        "codex", TeamSessionClear(team_id="test-team", idempotency_key="clear-early")
    )
    w_old = domain.delegate("local", work(idempotency_key="w-old"))
    domain.record_session(
        {**w_old, "state": "completed", "session_generation": 0},
        {"session_id": "s-old", "adapter": "codex"},
    )
    assert domain.session("codex", session_request())["session"] is None
    # A work claimed after the clear (generation 1) records a fresh session.
    w_new = domain.delegate("local", work(idempotency_key="w-new"))
    domain.record_session(
        {**w_new, "state": "completed", "session_generation": 1},
        {"session_id": "s-new", "adapter": "codex"},
    )
    assert domain.session("codex", session_request())["session"]["session_id"] == "s-new"


def test_unknown_recovery_keeps_the_reservation_identity(domain):
    from kirabridge.team_manager import _native_evidence

    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    w1 = domain.delegate("local", work(idempotency_key="w1"))
    domain.record_session({**w1, "state": "active"}, {"session_id": "s1", "adapter": "codex"})
    # Crash recovery nests the last observation; record_session extracts it.
    native = _native_evidence(
        {
            "reason": "dispatcher_restart",
            "last_observation": {"session_id": "s1", "adapter": "codex"},
        }
    )
    domain.record_session({**w1, "state": "unknown"}, native)
    row = domain._session_row("test-team", "codex")
    assert row["state"] == "unknown" and row["session_id"] == "s1"


def test_unknown_recovery_without_a_fresh_session_id_keeps_identity(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    w1 = domain.delegate("local", work(idempotency_key="w1"))
    domain.record_session({**w1, "state": "active"}, {"session_id": "s1", "adapter": "codex"})
    domain.record_session({**w1, "state": "unknown"}, {})
    row = domain._session_row("test-team", "codex")
    assert row["state"] == "unknown" and row["session_id"] == "s1"


def test_unsupported_resume_adapter_never_stores_or_resumes(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    domain.config.agents["codex"] = AgentConfig(kind="opencode_acp")
    shared = domain.delegate("local", work())
    domain.record_session(
        {**shared, "state": "completed"}, {"session_id": "s1", "adapter": "opencode_acp"}
    )
    assert domain.session("codex", session_request())["session"] is None
    assert domain.resume_session(shared) is None


def test_authorize_execution_rejects_a_changed_adapter_after_claim(domain):
    import json as _json

    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    shared = domain.delegate("local", work(idempotency_key="w-sealed"))
    domain.record_session(
        {**shared, "state": "completed"}, {"session_id": "s1", "adapter": "codex"}
    )
    task_id = "team-" + shared["id"]
    domain.store.db.execute(
        "UPDATE team_work SET core_task_id=?, resume_session=? WHERE id=?",
        (task_id, "s1", shared["id"]),
    )
    now = time.time()
    domain.store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,updated,"
        "attempt) VALUES(?,?,?,?,?,?,?,?,?,1)",
        (
            task_id,
            "codex",
            task_id,
            "sealed-request-hash",
            "agent.execute",
            _json.dumps(
                {
                    "agent": "codex",
                    "prompt": "fixture",
                    "cwd": str(domain.config.team.workers["codex"].cwd),
                    "timeout": 2,
                    "resume_session": "s1",
                }
            ),
            "queued",
            now,
            now,
        ),
    )
    # The adapter changes between the sealed claim and the actual execution.
    domain.config.agents["codex"] = AgentConfig(kind="grok_acp")
    with pytest.raises(BridgeError) as error:
        domain.authorize_execution(domain.store.get(task_id, "codex"))
    assert error.value.code == "team_task_conflict"


def test_older_fresh_callback_cannot_replace_a_newer_slot(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    w0 = domain.delegate("local", work(idempotency_key="w0"))
    domain.record_session({**w0, "state": "completed"}, {"session_id": "s1", "adapter": "codex"})
    # A second fresh work supersedes with a different session id.
    w1 = domain.delegate("local", work(idempotency_key="w1"))
    domain.record_session({**w1, "state": "completed"}, {"session_id": "s2", "adapter": "codex"})
    assert domain.session("codex", session_request())["session"]["session_id"] == "s2"
    # A late callback from the older fresh work must not overwrite the newer slot.
    domain.record_session({**w0, "state": "completed"}, {"session_id": "s1", "adapter": "codex"})
    assert domain.session("codex", session_request())["session"]["session_id"] == "s2"


def test_unbound_legacy_work_is_rejected_after_clear(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    # Two clears establish a generation boundary beyond the legacy work's NULL.
    domain.clear_session("codex", TeamSessionClear(team_id="test-team", idempotency_key="clear-1"))
    domain.clear_session("codex", TeamSessionClear(team_id="test-team", idempotency_key="clear-2"))
    # A new run (bound to generation 2) records a fresh session.
    w_new = domain.delegate("local", work(idempotency_key="w-new"))
    domain.record_session(
        {**w_new, "state": "completed", "session_generation": 2},
        {"session_id": "s-new", "adapter": "codex"},
    )
    assert domain.session("codex", session_request())["session"]["session_id"] == "s-new"
    # An unbound legacy work (session_generation NULL) must not reactivate the slot.
    w_legacy = domain.delegate("local", work(idempotency_key="w-legacy"))
    domain.record_session(
        {**w_legacy, "state": "completed"},
        {"session_id": "s-legacy", "adapter": "codex"},
    )
    assert domain.session("codex", session_request())["session"]["session_id"] == "s-new"


def test_unknown_foreign_job_without_session_id_cannot_adopt_the_slot(domain):
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    w1 = domain.delegate("local", work(idempotency_key="w1"))
    domain.record_session({**w1, "state": "active"}, {"session_id": "s1", "adapter": "codex"})
    # A newer fresh work fails without any session id while w1 is still active.
    w2 = domain.delegate("local", work(idempotency_key="w2"))
    domain.record_session({**w2, "state": "unknown"}, {})
    # The slot must remain w1's reservation with its session identity intact.
    row = domain._session_row("test-team", "codex")
    assert row["session_id"] == "s1"
    assert row["work_id"] == w1["id"]
    assert row["state"] == "active"


def qwen_claimed_fixture(domain):
    from kirabridge.bridge_core.models import AgentInput

    domain.config.agents["codex"] = AgentConfig(
        kind="qwen_acp",
        model="fixture-model",
        qwen_auth_type="qwen-subscription",
        qwen_reasoning_effort="xhigh",
    )
    domain.config.team.workers["codex"].execution_scope = "separate_managed_session"
    first = domain.delegate("local", work(idempotency_key="qwen-first"))
    domain.record_session(
        {**first, "state": "completed"}, {"adapter": "qwen_acp", "session_id": "known-qwen"}
    )
    second = domain.delegate("local", work(idempotency_key="qwen-second"))
    claimed = domain.claim(second["id"])
    assert claimed["resume_session"] == "known-qwen"
    args = AgentInput(
        agent="codex",
        cwd=domain.config.team.workers["codex"].cwd,
        prompt="continue fixture",
        timeout=90,
        resume_session="known-qwen",
    )
    request = TaskRequest(
        task_id=claimed["core_task_id"],
        idempotency_key=claimed["core_task_id"],
        operation="agent.execute",
        arguments=args.model_dump(),
    )
    domain.seal_request(claimed["id"], request)
    domain.store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,"
        "created,updated,attempt) "
        "VALUES(?,?,?,?,?,?,'accepted',?,?,1)",
        (
            request.task_id,
            "codex",
            request.idempotency_key,
            digest(request.model_dump()),
            request.operation,
            canonical(request.arguments),
            time.time(),
            time.time(),
        ),
    )
    task = domain.store.get(request.task_id, "codex")
    return domain.qwen_session_proof(task, args), task, args, claimed


@pytest.mark.parametrize(
    "fault", ["owner", "cwd", "session", "cleared", "generation", "other_work", "unknown", "model"]
)
def test_qwen_owned_idle_resume_revalidates_seal_and_generation(domain, fault):
    proof, task, args, claimed = qwen_claimed_fixture(domain)
    profile = domain.config.agents["codex"]
    proof.validate_effect(task, args, profile)
    if fault == "owner":
        task = {**task, "principal": "grok"}
    if fault == "cwd":
        args = args.model_copy(update={"cwd": args.cwd + "/other"})
    if fault == "session":
        args = args.model_copy(update={"resume_session": "foreign"})
    if fault == "cleared":
        domain.clear_session(
            "codex", TeamSessionClear(team_id="test-team", idempotency_key="qwen-clear")
        )
    if fault == "generation":
        domain.store.db.execute(
            "INSERT INTO team_session_generations VALUES('test-team','codex',1)"
        )
    if fault == "other_work":
        domain.store.db.execute("UPDATE team_sessions SET work_id='different'")
    if fault == "unknown":
        domain.store.db.execute("UPDATE team_sessions SET state='unknown'")
    if fault == "model":
        domain.config.agents["codex"].model = "other"
    with pytest.raises(BridgeError):
        proof.validate_effect(task, args, profile)


def test_compact_board_prioritizes_active_without_exposing_content(domain):
    def assign(key):
        return domain.delegate("codex", work(assignee="grok", body="PRIVATE", idempotency_key=key))

    active = assign("old-active")
    done = assign("done")
    claimed = domain.claim(done["id"])
    observed = core(
        domain,
        claimed,
        evidence={
            "session_id": "PRIVATE",
            "raw": "PRIVATE",
            "prompt_tokens": 0,
            "completion_tokens": 12,
            "total_tokens": True,
            "budget": {"limit_usd": 3.5, "remaining_tokens": -1, "raw": "PRIVATE"},
        },
    )
    domain.bind_task(done["id"], observed)
    domain.finish(done["id"], "PRIVATE RESULT", {"metering": {"usage": {"total_tokens": 99}}})
    recent = assign("new-active")
    blocked = assign("blocked")
    domain.fail(blocked["id"], "blocked", "needs_input", {"raw": "PRIVATE"})
    page = domain.work_list("local", "test-team", limit=3, compact=True)
    assert set(page) == {"work", "truncated"} and page["truncated"] is True
    assert [row["id"] for row in page["work"]] == [recent["id"], active["id"], blocked["id"]]
    assert all("usage" not in row and "budget" not in row for row in page["work"])
    full = domain.work_list("local", "test-team", limit=4, compact=True)
    assert full["truncated"] is False
    last = full["work"][-1]
    assert last["id"] == done["id"]
    assert last["usage"] == {"prompt_tokens": 0, "completion_tokens": 12}
    assert last["budget"] == {"limit_usd": 3.5}
    assert "PRIVATE" not in canonical(full)
    assert all(
        not {"body", "result", "evidence", "resume_session"} & row.keys() for row in full["work"]
    )
    assert domain.work_list("local", "test-team", after=blocked["seq"], compact=True) == {
        "work": [],
        "truncated": False,
    }
    legacy = domain.work_list("local", "test-team", limit=1)
    assert legacy["next_cursor"] == active["seq"] and legacy["work"][0]["body"] == "PRIVATE"
    with pytest.raises(BridgeError):
        domain.work_list("local", "test-team", limit=101, compact=True)
    with pytest.raises(BridgeError):
        domain.work_list("outsider", "test-team", compact=True)


async def test_compact_board_is_opt_in_read_only_mcp(domain):
    from kirabridge.mcp_gateway.server import create_server

    tools = {tool.name: tool for tool in await create_server(domain.bridge).list_tools()}
    tool = tools["team_work_list"]
    assert tool.annotations.readOnlyHint is True
    assert tool.inputSchema["properties"]["compact"]["default"] is False


async def test_usage_receives_only_sealed_work_reference(domain, bridge, monkeypatch):
    item = domain.delegate("grok", work())
    task = core(domain, domain.claim(item["id"]), "accepted")
    monkeypatch.setattr(bridge, "teams", domain)
    seen = []

    def recorder(provider, *, work_id=None, **kwargs):
        seen.append((provider, work_id))

    monkeypatch.setattr(bridge.agents, "tollgate_recorder", lambda: recorder)
    monkeypatch.setattr(bridge.agents, "budget_note", AsyncMock(return_value={"decision": "allow"}))
    result = {
        "success": True,
        "evidence": {"reported_cost_usd": 0.25, "work_id": "tw-" + "a" * 32},
    }
    run = AsyncMock(return_value=result)
    monkeypatch.setattr(bridge.agents, "run_agent", run)
    await bridge._execute_operation(task, AsyncMock(), AsyncMock())
    assert seen == [("kirabridge", item["id"])]
    assert "work_id" not in run.call_args.kwargs
    domain.store.db.execute("UPDATE tasks SET request_hash='other' WHERE id=?", (task["id"],))
    with pytest.raises(BridgeError, match="sealed request"):
        await bridge._execute_operation(task, AsyncMock(), AsyncMock())
    assert len(seen) == 1


def test_observation_work_id_requires_current_membership_and_seal(domain, bridge):
    from kirabridge.observation_export import export_workflow_observations

    item = domain.delegate("grok", work())
    task = core(domain, domain.claim(item["id"]), "accepted")
    with domain.store.transaction():
        domain.store.audit("task.accepted", "codex", task["id"], {"work_id": "tw-" + "f" * 32})

    def event():
        result = export_workflow_observations(bridge, "codex", task_ids=[task["id"]])
        return result["events"][0]

    enriched = event()
    assert enriched["work_id"] == item["id"]
    assert enriched["source_id"].startswith("kb-work-")
    policy = domain.config.principals["codex"]
    policy.capabilities = [cap for cap in policy.capabilities if cap != "team.read"]
    legacy = event()
    assert "work_id" not in legacy
    assert legacy["source_id"].startswith("kb-audit-")
    assert legacy["event_id"] == enriched["event_id"]
    policy.capabilities.append("team.read")
    assert event() == enriched
    db = domain.store.db
    db.execute("UPDATE team_members SET active=0 WHERE principal='codex'")
    assert "work_id" not in event()
    db.execute("UPDATE team_members SET active=1 WHERE principal='codex'")
    db.execute("UPDATE tasks SET request_hash=? WHERE id=?", ("c" * 64, task["id"]))
    assert "work_id" not in event()


def test_observation_mixed_pages_keep_one_source_without_inheriting_references(domain, bridge):
    from kirabridge.observation_export import export_workflow_observations

    item = domain.delegate("grok", work())
    task = core(domain, domain.claim(item["id"]), "accepted")
    with domain.store.transaction():
        domain.store.db.execute(
            "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,"
            "created,updated) "
            "SELECT 'standalone',principal,'independent',request_hash,operation,args,state,"
            "created,updated FROM tasks WHERE id=?",
            (task["id"],),
        )
        for key in ("standalone", task["id"]):
            domain.store.audit("task.accepted", "codex", key, {"work_id": item["id"]})

    def page(cursor=0):
        return export_workflow_observations(
            bridge, "codex", task_ids=["standalone", task["id"]], cursor=cursor, limit=1
        )

    first = page()
    second = page(first["next_cursor"])
    assert first["source_id"] == second["source_id"]
    assert "work_id" not in first["events"][0]
    assert second["events"][0].get("work_id") == item["id"], (first, second)
    domain.store.db.execute("ALTER TABLE team_work RENAME COLUMN core_request_hash TO old_hash")
    historical = page(first["next_cursor"])
    assert historical["source_id"].startswith("kb-audit-")
    assert "work_id" not in historical["events"][0]
