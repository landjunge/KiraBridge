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
from kirabridge.bridge_core.config import CodexReturnBinding, NativeCodexBinding
from kirabridge.bridge_core.models import BridgeError, canonical
from kirabridge.mcp_gateway.server import create_server
from kirabridge.session_identity import HEADER, end, issue
from kirabridge.team_manager.models import (
    TeamSessionClear,
    TeamWorkClaim,
    TeamWorkComplete,
    TeamWorkProgress,
)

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
    assert "progress_evidence" not in domain.work_get("local", TEAM, item["id"])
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


def test_running_worker_must_have_exact_live_task(domain, tmp_path):
    session, _ = issue(domain.store, "codex", "codex")
    other, _ = issue(domain.store, "codex", "codex")
    thread = "11111111-1111-7111-8111-111111111111"
    routes = domain.config.visible_handoffs
    domain.config.team.workers["codex"].execution_scope = "existing_native_codex_root"
    routes.native_codex = NativeCodexBinding(
        session_id=thread,
        thread_id=thread,
        source="cli",
        codex_home=str(tmp_path),
        host_executable=str(tmp_path / "codex"),
    )
    routes.codex_return = CodexReturnBinding(host_session=session, thread_id=thread)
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
            (
                task["id"],
                now,
                canonical(
                    {
                        "evidence_type": "native_codex_turn_accepted",
                        "session_id": thread,
                        "thread_id": thread,
                        "turn_id": "turn",
                    }
                ),
            ),
        )
        domain.bind_task(item["id"], domain.store.get(task["id"]))
    db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (task["id"],))
    with pytest.raises(BridgeError, match="active"):
        domain.work_progress("codex", report(items[1]), session=session)
    for wrong in (None, other):
        with pytest.raises(BridgeError, match="session"):
            domain.work_progress("codex", report(items[0]), session=wrong)
    assert (
        domain.work_progress("codex", report(items[0]), session=session)["progress"]["status"]
        == "progress"
    )
    routes.codex_return = CodexReturnBinding(host_session=other, thread_id=thread)
    for wrong in (session, other):
        with pytest.raises(BridgeError, match="session"):
            domain.work_progress("codex", report(items[0]), session=wrong)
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


def test_gateway_worker_binding_survives_retries_and_rejects_sibling(domain, monkeypatch):
    item = domain.delegate("local", work(assignee="chatgpt"))
    first, key = issue(domain.store, "chatgpt", "chatgpt")
    other, other_key = issue(domain.store, "chatgpt", "chatgpt")
    monkeypatch.setattr(domain.bridge, "teams", domain)
    monkeypatch.setattr(domain.bridge.security, "authenticate", lambda _: "chatgpt")
    gateway = create_server(domain.bridge, transport="http")

    def invoke(tool, payload, header):
        headers = {"authorization": "Bearer fixture", HEADER: header}
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
        )
        return gateway._tool_manager.get_tool("team_work_" + tool).fn(payload, ctx)

    owner = first + ":" + key
    sibling = other + ":" + other_key
    fields = dict(team_id=TEAM, work_id=item["id"])
    claim = TeamWorkClaim(**fields, idempotency_key="claim")
    complete = TeamWorkComplete(**fields, result="Done", idempotency_key="end")
    assert "error" in invoke("complete", complete, sibling)
    assert "error" in invoke("claim", claim, None)
    for tool, request in [("claim", claim), ("progress", report(item)), ("complete", complete)]:
        receipt = invoke(tool, request, owner)
        assert invoke(tool, request, owner) == receipt
        proof = receipt if tool == "progress" else receipt["evidence"]
        assert proof["worker_session"] == first and proof["session_generation"] == 0
        assert key not in canonical(receipt)
        for header in (sibling, None, first + ":bad"):
            assert invoke(tool, request, header)["error"]["code"] == "session_unauthorized"
        fresh = request.model_copy(update={"idempotency_key": "another"})
        assert "error" in invoke(tool, fresh, sibling)
    events = [
        e
        for e in domain.events("local", TEAM)["events"]
        if e["kind"] in {"team.work_received", "team.work_progress", "team.work_completed"}
    ]
    assert len(events) == 3
    for event in events:
        assert event["metadata"]["worker_session"] == first
        assert event["metadata"]["session_generation"] == 0
        assert key not in canonical(event)
    domain.clear_session("chatgpt", TeamSessionClear(team_id=TEAM, idempotency_key="reset"))
    assert "error" in invoke("complete", complete, owner)
    assert "error" in invoke("claim", claim, owner)
    end(domain.store, first)
    assert "error" in invoke("complete", complete, owner)


def confirm_launch(store, task_id, *, generation=True, state="completed"):
    from kirabridge.session_identity import record_launch

    store.db.execute(
        "INSERT INTO tasks(id,principal,idem,request_hash,operation,args,state,created,updated) "
        "VALUES(?,'local',?,'hash','session.open','{}','running',1,1)",
        (task_id, task_id),
    )
    if generation:
        record_launch(store, task_id, {"boot": "boot-fixture", "pid": 11, "birth": "12"})
    store.db.execute("UPDATE tasks SET state=? WHERE id=?", (state, task_id))


@pytest.mark.parametrize("case", ["missing", "no_generation", "running", "failed"])
def test_unconfirmed_launch_cannot_claim(domain, case):
    item = domain.delegate("local", work(assignee="chatgpt"))
    session, _ = issue(domain.store, "chatgpt", "chatgpt", launch_task_id="unproven")
    if case != "missing":
        confirm_launch(
            domain.store,
            "unproven",
            generation=case != "no_generation",
            state="completed" if case == "no_generation" else case,
        )
    claim = TeamWorkClaim(team_id=TEAM, work_id=item["id"], idempotency_key="claim")
    with pytest.raises(BridgeError) as error:
        domain.work_claim("chatgpt", claim, session=session)
    assert error.value.code == "session_unauthorized"
    assert domain._work(item["id"])["state"] == "queued_manual"


@pytest.mark.parametrize("change", ["end", "archive", "clear", "process", "legacy"])
def test_worker_claim_cannot_be_revived(domain, change):
    item = domain.delegate("local", work(assignee="chatgpt"))
    session, _ = issue(domain.store, "chatgpt", "chatgpt", launch_task_id="control-test")
    confirm_launch(domain.store, "control-test")
    fields = dict(team_id=TEAM, work_id=item["id"])
    claim = TeamWorkClaim(**fields, idempotency_key="claim")
    domain.work_claim("chatgpt", claim, session=session)
    domain.work_progress("chatgpt", report(item), session=session)
    db = domain.store.db
    if change == "end":
        end(domain.store, session)
    elif change == "archive":
        db.execute("UPDATE host_session_launches SET archived_at=1")
    elif change == "clear":
        domain.clear_session("chatgpt", TeamSessionClear(team_id=TEAM, idempotency_key="clear"))
    elif change == "process":
        db.execute("UPDATE host_session_launches SET process_generation='changed'")
    else:
        db.execute("DELETE FROM team_work_reporters")
    complete = TeamWorkComplete(**fields, result="No", idempotency_key="end", success=False)
    assert "progress" not in compact(domain)
    before = domain.events("local", TEAM)
    for fn, request in [
        (domain.work_claim, claim),
        (domain.work_progress, report(item)),
        (domain.work_complete, complete),
    ]:
        with pytest.raises(BridgeError, match="session"):
            fn("chatgpt", request, session=session)
    assert domain.events("local", TEAM) == before
    assert domain._work(item["id"])["state"] == "accepted_manual"


def targeted_claim(domain):
    session, _ = issue(domain.store, "chatgpt", "chatgpt", launch_task_id="synthetic")
    confirm_launch(domain.store, "synthetic")
    item = domain.delegate("local", work(assignee="chatgpt", assignee_session=session))
    assert "progress_evidence" not in domain.work_get("local", TEAM, item["id"])
    claim = TeamWorkClaim(team_id=TEAM, work_id=item["id"], idempotency_key="claim")
    domain.work_claim("chatgpt", claim, session=session)
    assert "progress_evidence" not in domain.work_get("local", TEAM, item["id"])
    return item, session


def test_work_get_projects_latest_targeted_report_without_side_effects(domain, monkeypatch):
    item, session = targeted_claim(domain)
    monkeypatch.setattr(domain.bridge, "teams", domain)
    monkeypatch.setattr(domain.bridge.security, "authenticate", lambda _: "observer")
    gateway = create_server(domain.bridge, transport="http")
    handler = gateway._tool_manager.get_tool("team_work_get")
    headers = {"authorization": "Bearer fixture"}
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))
    domain.config.principals["observer"].capabilities = ["team.read"]
    db = domain.store.db
    for i, status in enumerate(("progress", "progress", "blocked", "progress")):
        request = report(item, str(i), "PRIVATE REPORT", status)
        seq = domain.work_progress("chatgpt", request, session=session)["progress"]["seq"]
        before = db.total_changes
        db.execute("PRAGMA query_only=ON")
        try:
            row = handler.fn(TEAM, item["id"], ctx)
            assert row == domain.work_get("observer", TEAM, item["id"])
        finally:
            db.execute("PRAGMA query_only=OFF")
        assert db.total_changes == before
        assert row["state"] == "accepted_manual" and "PRIVATE REPORT" not in canonical(row)
        assert type(seq) is int and seq > 0
        assert row["progress_evidence"] == dict(
            seq=seq,
            status=status,
            worker_session=session,
            session_generation=0,
            principal="chatgpt",
        )
        assert row["evidence"]["kind"] == "assignee_receipt"
        assert "progress_evidence" not in domain._work(item["id"])
    finish = TeamWorkComplete(
        team_id=TEAM, work_id=item["id"], result="Done", idempotency_key="end"
    )
    domain.work_complete("chatgpt", finish, session=session)
    assert "progress_evidence" not in handler.fn(TEAM, item["id"], ctx)


@pytest.mark.parametrize(
    "change",
    [
        "end",
        "archive",
        "generation",
        "reporter",
        "rights",
        "wrong-session",
        "principal",
        "wrong-generation",
        "bool-generation",
        "status",
        "malformed",
        "receipt",
        "handoff",
        "refresh",
    ],
)
def test_work_get_never_falls_back_to_an_older_report(domain, change):
    item, session = targeted_claim(domain)
    for key in ("first", "latest"):
        seq = domain.work_progress("chatgpt", report(item, key), session=session)["progress"]["seq"]
    assert domain.work_get("local", TEAM, item["id"])["progress_evidence"]["seq"] == seq
    db = domain.store.db
    if change == "end":
        end(domain.store, session)
    elif change == "archive":
        db.execute("UPDATE host_session_launches SET archived_at=1 WHERE session_id=?", (session,))
    elif change == "generation":
        db.execute("INSERT OR REPLACE INTO team_session_generations VALUES(?,'chatgpt',1)", (TEAM,))
    elif change == "reporter":
        db.execute("DELETE FROM team_work_reporters WHERE work_id=?", (item["id"],))
    elif change == "rights":
        domain.config.principals["chatgpt"].capabilities = ["team.read"]
    elif change == "principal":
        db.execute("UPDATE team_events SET principal='local' WHERE seq=?", (seq,))
    elif change == "receipt":
        db.execute("UPDATE team_work SET evidence='{}' WHERE id=?", (item["id"],))
    elif change == "malformed":
        db.execute("UPDATE team_events SET metadata='broken' WHERE seq=?", (seq,))
    elif change in ("handoff", "refresh"):
        kind = "handoff_accepted" if change == "handoff" else "session_refreshed"
        domain._event(TEAM, "local", "team.coordinator_" + kind)
    else:
        meta = dict(worker_session=session, session_generation=0, status="progress")
        meta.update(
            {
                "wrong-session": dict(worker_session="chatgpt#2"),
                "wrong-generation": dict(session_generation=1),
                "bool-generation": dict(session_generation=False),
                "status": dict(status="running"),
            }[change]
        )
        db.execute("UPDATE team_events SET metadata=? WHERE seq=?", (canonical(meta), seq))
    assert "progress_evidence" not in domain.work_get("local", TEAM, item["id"])


def test_role_round_trip_requires_a_new_progress_event(domain):
    from kirabridge.team_manager.models import TeamRoleSet

    session = issue(domain.store, "local", "local")[0]
    item = domain.delegate("chatgpt", work(assignee="local", assignee_session=session))
    claim = TeamWorkClaim(team_id=TEAM, work_id=item["id"], idempotency_key="accept")
    domain.work_claim("local", claim, session=session)
    domain.work_progress("local", report(item), session=session)
    for revision, role in enumerate(("observer", "worker"), 1):
        domain.set_role(
            "chatgpt",
            TeamRoleSet(
                team_id=TEAM,
                member="local",
                role=role,
                expected_revision=revision,
                idempotency_key=role,
            ),
        )
        assert "progress_evidence" not in domain.work_get("chatgpt", TEAM, item["id"])
    domain.work_progress("local", report(item), session=session)
    assert "progress_evidence" not in domain.work_get("chatgpt", TEAM, item["id"])
    latest = domain.work_progress("local", report(item, "fresh"), session=session)
    assert (
        domain.work_get("chatgpt", TEAM, item["id"])["progress_evidence"]["seq"]
        == latest["progress"]["seq"]
    )


def test_chatgpt_event_route_checks_exact_active_worker_before_and_after_claim(domain):
    session, _ = issue(domain.store, "local", "local")
    item = domain.delegate(
        "chatgpt",
        work(assignee="local", assignee_session=session, idempotency_key="scoped-chat-event"),
    )
    identifier = item["id"]
    assert domain.work_get("chatgpt", TEAM, identifier)["chatgpt_event_route_active"] is True
    assert "chatgpt_event_route_active" not in domain.work_get("observer", TEAM, identifier)
    domain.work_claim(
        "local",
        TeamWorkClaim(team_id=TEAM, work_id=identifier, idempotency_key="claim-event"),
        session=session,
    )
    assert domain.work_get("chatgpt", TEAM, identifier)["chatgpt_event_route_active"] is True
    end(domain.store, session)
    assert domain.work_get("chatgpt", TEAM, identifier)["chatgpt_event_route_active"] is False
