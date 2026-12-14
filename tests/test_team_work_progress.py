"""Worker status is an event, never a second claim, submission or completion."""

import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from test_team_manager import core, work
from test_team_manager import domain as domain_fixture

from kirabridge import cli
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.mcp_gateway.server import create_server
from kirabridge.team_manager.models import TeamWorkClaim, TeamWorkComplete, TeamWorkProgress

domain = domain_fixture
TEAM = "test-team"


def report(item, key="p1", summary="Part one ready", status="progress", **kwargs):
    return TeamWorkProgress(
        team_id=TEAM,
        work_id=item["id"],
        summary=summary,
        status=status,
        idempotency_key=key,
        **kwargs,
    )


def accept(domain, item):
    domain.work_claim(
        "chatgpt", TeamWorkClaim(team_id=TEAM, work_id=item["id"], idempotency_key="claim")
    )


def compact(domain):
    return domain.work_list("local", TEAM, compact=True)["work"][0]


def test_progress_is_idempotent_and_blocker_is_temporary(domain):
    domain.config.team.coordinator_resume = True
    item = domain.delegate("codex", work(assignee="chatgpt", body="PRIVATE BODY"))
    accept(domain, item)
    before = domain._work(item["id"])
    domain.wake.clear()
    first = report(item)
    receipt = domain.work_progress("chatgpt", first)
    blocked = report(item, "p2", "Waiting for review", "blocked")
    hold = domain.work_progress("chatgpt", blocked)
    assert hold["progress"]["status"] == "blocked"
    assert domain.work_progress("chatgpt", blocked) == hold
    assert domain.work_progress("chatgpt", first) == receipt
    assert compact(domain)["progress"] == hold["progress"]
    assert compact(domain)["state"] == "accepted_manual"
    assert "PRIVATE BODY" not in canonical(compact(domain))
    with pytest.raises(BridgeError) as conflict:
        domain.work_progress("chatgpt", report(item, status="blocked"))
    assert conflict.value.code == "idempotency_conflict"
    resumed = domain.work_progress("chatgpt", report(item, "p3", "Review done"))
    assert compact(domain)["progress"] == resumed["progress"]
    assert resumed["progress"]["status"] == "progress"
    assert domain._work(item["id"]) == before
    assert not domain.wake.is_set() and not domain.resume_coordinators()
    assert not domain.store.db.execute("SELECT 1 FROM completion_notices").fetchone()
    assert not domain.store.db.execute("SELECT 1 FROM tasks").fetchone()
    assert domain.bridge.team_dispatcher.ping_worker is None
    events = domain.events("local", TEAM)["events"]
    assert [r["metadata"]["status"] for r in events if r["kind"] == "team.work_progress"] == [
        "progress",
        "blocked",
        "progress",
    ]
    domain.work_complete(
        "chatgpt",
        TeamWorkComplete(team_id=TEAM, work_id=item["id"], result="Done", idempotency_key="end"),
    )
    assert "progress" not in compact(domain)
    with pytest.raises(BridgeError, match="active"):
        domain.work_progress("chatgpt", report(item, "p4"))


def test_progress_requires_active_assignee_and_current_membership(domain):
    item = domain.delegate("local", work(assignee="chatgpt"))
    request = report(item)
    with pytest.raises(BridgeError, match="active"):
        domain.work_progress("chatgpt", request)
    accept(domain, item)
    for actor in ("local", "grok", "observer", "outsider"):
        with pytest.raises(BridgeError):
            domain.work_progress(actor, request)
    with pytest.raises(BridgeError):
        domain.work_progress("chatgpt", request.model_copy(update={"team_id": "other"}))
    domain.store.db.execute("UPDATE team_members SET active=0 WHERE principal='chatgpt'")
    with pytest.raises(BridgeError):
        domain.work_progress("chatgpt", request)
    assert "progress" not in compact(domain)


def test_running_worker_must_have_exact_live_task(domain):
    items = [domain.delegate("local", work(idempotency_key=k)) for k in ("one", "two")]
    db = domain.store.db
    for item in items:
        claimed = domain.claim(item["id"])
        with pytest.raises(BridgeError, match="active"):
            domain.work_progress("codex", report(item))
        task = core(domain, claimed, state="running")
        now = time.time()
        db.execute(
            "UPDATE tasks SET receipt=?,started=?,lease_owner=?,lease_until=? WHERE id=?",
            ("fixture", now, domain.bridge.tasks.owner, now + 60, task["id"]),
        )
        db.execute(
            "INSERT INTO events(task_id,at,state,evidence) VALUES(?,?,'running',?)",
            (task["id"], now, canonical({"event": "turn.started", "session_id": "fixture"})),
        )
        domain.bind_task(item["id"], domain.store.get(task["id"]))
    db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
    with pytest.raises(BridgeError, match="active"):
        domain.work_progress("codex", report(items[1]))
    assert domain.work_progress("codex", report(items[0]))["progress"]["status"] == "progress"
    assert db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 2


@pytest.mark.parametrize("value", ["", "  ", "a\nb", "x" * 241, "\x1b[31m"])
def test_summary_is_short_and_cannot_override_identity(value):
    with pytest.raises(ValidationError):
        report({"id": "work"}, summary=value)
    with pytest.raises(ValidationError):
        report({"id": "work"}, principal="codex")


def test_cli_and_mcp_share_the_same_contract(domain, monkeypatch, capsys):
    item = domain.delegate("local", work(assignee="chatgpt"))
    accept(domain, item)
    monkeypatch.setattr(domain.bridge, "teams", domain)
    server = create_server(domain.bridge, principal="chatgpt")
    pool = MagicMock()
    pool.__aenter__.return_value = pool
    pool.connect = AsyncMock()

    async def invoke(peer, tool, args):
        fn = server._tool_manager.get_tool(tool).fn
        if tool == "team_work_progress":
            payload = TeamWorkProgress.model_validate(args["request"])
            result = fn(payload, None)
        else:
            assert tool == "team_work_list" and args["compact"]
            result = fn(ctx=None, **args)
        return SimpleNamespace(structuredContent=result)

    pool.call = AsyncMock(side_effect=invoke)
    monkeypatch.setattr("kirabridge.mcp_gateway.client.MCPClientPool", lambda **kw: pool)
    monkeypatch.setattr("kirabridge.local_runtime.peer", lambda *args: "fixture")
    monkeypatch.setattr(cli, "load_config", lambda *args: domain.config)

    def call(*args):
        monkeypatch.setattr(sys, "argv", ["kirabridge", "--principal", "chatgpt", "team", *args])
        cli.main()
        return json.loads(capsys.readouterr().out)

    result = call("progress", TEAM, item["id"], "Waiting", "--blocked", "--key", "cli-step")
    assert result["progress"]["status"] == "blocked"
    assert call("progress", TEAM, item["id"], "Waiting", "--blocked", "--key", "cli-step") == result
    snapshot = call("work", TEAM, "--compact", "--limit", "1")
    assert set(snapshot) == {"work", "truncated"}
    assert snapshot["work"][0]["progress"] == result["progress"]
