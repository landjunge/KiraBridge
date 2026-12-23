"""Fresh work outcomes use the same isolated transport as session-bound replies."""

from types import SimpleNamespace

import pytest
from test_team_codex_return import TEAM, Host, configure, events
from test_team_manager import domain as domain_fixture
from test_team_manager import work

from kirabridge.mcp_gateway.server import create_server
from kirabridge.session_identity import HEADER, end, issue
from kirabridge.team_manager.models import TeamWorkClaim, TeamWorkComplete

domain = domain_fixture


def setup(domain, tmp_path, *, uncertain=False):
    dispatcher = configure(domain, tmp_path)
    host = Host(domain.config.visible_handoffs.native_codex, uncertain=uncertain)
    host.cwd = domain.config.team.workers["codex"].cwd
    dispatcher.codex_host = host
    return dispatcher, host, domain.config.visible_handoffs.codex_return.host_session


def assign(domain, session, key="order"):
    return domain.delegate(
        "codex",
        work(team_id=TEAM, assignee="local", body="PRIVATE BODY", idempotency_key=key),
        session=session,
    )


@pytest.mark.parametrize("outcome", ["completed", "blocked", "failed", "uncertain"])
async def test_fresh_work_once(domain, tmp_path, outcome):
    dispatcher, host, session = setup(domain, tmp_path, uncertain=outcome == "uncertain")
    item = assign(domain, session)
    if outcome == "completed":
        domain.work_claim(
            "local",
            TeamWorkClaim(team_id=TEAM, work_id=item["id"], idempotency_key="claim"),
        )
    for _ in range(2):
        if outcome == "completed":
            domain.work_complete(
                "local",
                TeamWorkComplete(
                    team_id=TEAM,
                    work_id=item["id"],
                    result="PRIVATE RESULT",
                    idempotency_key="done",
                ),
            )
        else:
            domain.fail(
                item["id"], "failed" if outcome == "failed" else "blocked", "needs_input", {}
            )
        await dispatcher.ping_worker
    assert len(host.deliveries) == 1, events(domain, item)
    identifier, body, _ = host.deliveries[0]
    assert identifier == item["id"] and item["id"] in body and TEAM in body
    assert domain._work(identifier)["state"] in body and "PRIVATE" not in body
    kind, proof = events(domain, item)[-1]
    if outcome == "uncertain":
        assert kind == "team.message_native_ping_unknown"
    else:
        assert kind == "team.message_native_ping_submitted" and proof["input_accepted"]
    assert not proof["automatic_retry"]
    assert not domain.pending_native_pings() and not domain.resume_coordinators()
    assert not domain.store.db.execute("SELECT 1 FROM team_messages").fetchone()
    assert not domain.store.db.execute("SELECT 1 FROM team_coordinator_resumes").fetchone()


@pytest.mark.parametrize(
    "case", ["missing", "foreign", "ended", "binding", "role", "resume", "old"]
)
async def test_no_late_enrollment_or_retarget(domain, tmp_path, case):
    dispatcher, host, session = setup(domain, tmp_path)
    origin = session
    if case == "missing":
        origin = None
    if case == "foreign":
        origin = issue(domain.store, "codex", "codex")[0]
    if case in {"resume", "old"}:
        domain.config.team.coordinator_resume = True
    item = assign(domain, origin)
    if case == "old":
        domain.config.team.coordinator_resume = False
    if case == "ended":
        end(domain.store, session)
    if case == "binding":
        domain.config.visible_handoffs.native_codex.thread_id = (
            "22222222-2222-7222-8222-222222222222"
        )
    if case == "role":
        domain.store.db.execute("UPDATE teams SET revision=revision+1 WHERE id=?", (TEAM,))
    assert assign(domain, session)["id"] == item["id"]
    domain.fail(item["id"], "blocked", "needs_input", {})
    assert dispatcher.ping_worker is None and not host.deliveries


async def test_shared_writer_busy_no_queue_or_replay(domain, tmp_path):
    dispatcher, host, session = setup(domain, tmp_path)
    first, second = assign(domain, session), assign(domain, session, "second")
    domain.fail(first["id"], "blocked", "needs_input", {})
    domain.fail(second["id"], "blocked", "needs_input", {})
    await dispatcher.ping_worker
    domain.fail(second["id"], "blocked", "needs_input", {})
    assert [entry[0] for entry in host.deliveries] == [first["id"]]
    assert events(domain, second)[-1][1]["reason"] == "execution_busy"


async def test_binding_ends_during_prepare(domain, tmp_path, monkeypatch):
    dispatcher, host, session = setup(domain, tmp_path)
    item = assign(domain, session)
    prepare = host.prepare

    async def revoke(binding):
        result = await prepare(binding)
        end(domain.store, session)
        return result

    monkeypatch.setattr(host, "prepare", revoke)
    domain.fail(item["id"], "blocked", "needs_input", {})
    await dispatcher.ping_worker
    assert not host.deliveries and host.prepare_calls == 1


async def test_gateway_checks_origin_before_creation(domain, tmp_path, monkeypatch):
    dispatcher, host, _ = setup(domain, tmp_path)
    session, key = issue(domain.store, "codex", "codex")
    handoffs = domain.config.visible_handoffs
    handoffs.codex_return = handoffs.codex_return.model_copy(update={"host_session": session})
    monkeypatch.setattr(domain.bridge, "teams", domain)
    monkeypatch.setattr(domain.bridge.security, "authenticate", lambda _: "codex")
    gateway = create_server(domain.bridge, transport="http")
    create = gateway._tool_manager.get_tool("team_work_create").fn
    headers = {"authorization": "Bearer fixture", HEADER: session + ":wrong"}
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(headers=headers)))
    request = work(team_id=TEAM, assignee="local")
    assert create(request, ctx)["error"]["code"] == "session_unauthorized"
    headers[HEADER] = session + ":" + key
    item = create(request, ctx)
    domain.fail(item["id"], "blocked", "needs_input", {})
    await dispatcher.ping_worker
    assert len(host.deliveries) == 1


async def test_rolled_back_outcome_never_reaches_host(domain, tmp_path):
    dispatcher, host, session = setup(domain, tmp_path)
    item = assign(domain, session)
    with pytest.raises(RuntimeError, match="abort"):
        with domain.store.transaction():
            domain.fail(item["id"], "blocked", "needs_input", {})
            raise RuntimeError("abort")
    await dispatcher.ping_worker
    assert host.prepare_calls == 0 and not host.deliveries
    assert events(domain, item)[-1][0] == "team.work_created"
    domain.fail(item["id"], "blocked", "needs_input", {})
    await dispatcher.ping_worker
    assert len(host.deliveries) == 1


async def test_core_blocker_respects_sender_grants(domain, tmp_path):
    from test_team_manager import core

    dispatcher, host, session = setup(domain, tmp_path)
    item = domain.delegate("codex", work(team_id=TEAM, assignee="grok"), session=session)
    claimed = domain.claim(item["id"])
    observed = core(domain, claimed, state="blocked", error={"code": "needs_input"})
    domain.bind_task(item["id"], observed)
    await dispatcher.ping_worker
    assert events(domain, item)[-1][0] == "team.message_native_ping_denied"
    assert not host.deliveries
    domain.config.principals["grok"].message_peers = ["codex"]
    domain.bind_task(item["id"], observed)
    assert sum(kind == "team.work_wake_requested" for kind, _ in events(domain, item)) == 1


async def test_visible_work_return_requires_fresh_input_receipt(domain, tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from test_codex_interim import setup_input
    from test_team_codex_return import THREAD

    dispatcher = configure(domain, tmp_path, visible=True)
    transport = {}
    await setup_input(domain.bridge, transport, monkeypatch)
    observer = domain.bridge.visible_handoffs.codex_reply
    cursor = dict(
        path="fixture",
        binding_origin="process_writer_discovery",
        offset=0,
        device=1,
        inode=2,
        process_identity="exact",
        thread_id=THREAD,
    )
    monkeypatch.setattr(
        observer, "prepare", AsyncMock(return_value={"state": "ready", "cursor": cursor})
    )
    monkeypatch.setattr(observer, "check_return_window", AsyncMock())
    monkeypatch.setattr(observer, "input_receipt", AsyncMock(return_value=None))
    item = assign(domain, domain.config.visible_handoffs.codex_return.host_session)
    domain.fail(item["id"], "blocked", "needs_input", {})
    await dispatcher.ping_worker
    domain.fail(item["id"], "blocked", "needs_input", {})
    assert [entry[0] for entry in transport["literal_calls"]] == ["paste", "return"]
    assert item["id"] in transport["literal_calls"][0][1]
    kind, proof = events(domain, item)[-1]
    assert kind == "team.message_native_ping_unknown" and proof["input_accepted"] is None
