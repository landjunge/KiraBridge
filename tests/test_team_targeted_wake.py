"""Only the original, still authorized session pair can return a fresh event."""

import asyncio

import pytest
from test_team_manager import domain as domain_fixture
from test_team_manager import work
from test_team_work_wake import TEAM, events, setup

from kirabridge.session_identity import end, issue
from kirabridge.team_manager import TeamManager
from kirabridge.team_manager.models import TeamWorkClaim, TeamWorkComplete, TeamWorkProgress

domain = domain_fixture


def accepted(team, origin, worker):
    item = team.delegate("codex", work(team_id=TEAM, assignee_session=worker), session=origin)
    ref = dict(team_id=TEAM, work_id=item["id"])
    team.work_claim("codex", TeamWorkClaim(**ref, idempotency_key="claim"), session=worker)
    return item, ref


@pytest.mark.parametrize("uncertain", [False, True])
async def test_separate_events_once_even_across_restart(domain, tmp_path, uncertain):
    dispatcher, host, origin = setup(domain, tmp_path, uncertain=uncertain)
    worker = issue(domain.store, "codex", "codex")[0]
    item, ref = accepted(domain, origin, worker)
    assert dispatcher.ping_worker is None
    assert not any(kind == "team.work_wake_requested" for kind, _ in events(domain, item))
    sources = []
    for key, status in enumerate(("progress", "progress", "blocked", "progress")):
        update = TeamWorkProgress(**ref, status=status, summary="PRIVATE", idempotency_key=str(key))
        receipt = domain.work_progress("codex", update, session=worker)
        assert receipt["progress"]["status"] == status
        sources.append(receipt["progress"]["seq"])
        assert domain.work_progress("codex", update, session=worker) == receipt
        await dispatcher.ping_worker
        assert domain.work_progress("codex", update, session=worker) == receipt
    finish = TeamWorkComplete(**ref, result="PRIVATE", success=False, idempotency_key="finish")
    domain.work_complete("codex", finish, session=worker)
    await dispatcher.ping_worker
    rows = events(domain, item)
    requested = [m["event_seq"] for kind, m in rows if kind == "team.work_wake_requested"]
    attempts = [m for kind, m in rows if kind == "team.work_wake_requested"]
    phases = ["started", "progress", "blocked", "progress", "failed"]
    assert [m["state"] for m in attempts] == phases
    assert requested[:-1] == sources
    assert len({m["return_target"] for m in attempts}) == 1
    outcome = "unknown" if uncertain else "submitted"
    assert [
        m["event_seq"] for kind, m in rows if kind.endswith("_" + outcome) and "ping" in kind
    ] == requested
    assert len(set(requested)) == len(host.deliveries) == len(phases)
    for (wid, body, _), seq, status in zip(host.deliveries, requested, phases, strict=True):
        assert wid == item["id"] and f"event_seq={seq}" in body and status in body
        assert "PRIVATE" not in body
    fresh = TeamManager(domain.bridge)
    dispatcher.teams = fresh
    dispatcher.ping_worker = None
    assert not fresh.pending_native_pings() and not fresh.resume_coordinators()
    fresh.work_complete("codex", finish, session=worker)
    assert dispatcher.ping_worker is None and host.prepare_calls == len(phases)


@pytest.mark.parametrize(
    "change",
    ["revision", "role", "inactive", "origin", "worker", "identity", "generation", "grant", "host"],
)
async def test_recheck_at_input_boundary(domain, tmp_path, change, monkeypatch):
    dispatcher, host, origin = setup(domain, tmp_path)
    worker = issue(domain.store, "codex", "codex")[0]
    item, ref = accepted(domain, origin, worker)
    db = domain.store.db

    async def deliver(binding, prepared, wid, body, before_send):
        assert prepared["work_event_seq"]
        if change == "revision":
            db.execute("UPDATE teams SET revision=revision+1 WHERE id=?", (TEAM,))
        if change == "role":
            db.execute(
                "UPDATE team_members SET role='worker' WHERE team_id=? AND principal='codex'",
                (TEAM,),
            )
        if change == "inactive":
            db.execute(
                "UPDATE team_members SET active=0 WHERE team_id=? AND principal='codex'", (TEAM,)
            )
        if change in {"origin", "worker"}:
            end(domain.store, origin if change == "origin" else worker)
        if change == "identity":
            db.execute("UPDATE host_sessions SET created=created+1 WHERE id=?", (origin,))
        if change == "generation":
            db.execute(
                "INSERT OR REPLACE INTO team_session_generations VALUES(?,'codex',42)", (TEAM,)
            )
        if change == "grant":
            domain.config.principals["codex"].capabilities.remove("session.input")
        await before_send({"host_generation": "changed"} if change == "host" else {})
        host.deliveries.append(wid)

    monkeypatch.setattr(host, "deliver", deliver)
    finish = TeamWorkComplete(**ref, result="done", idempotency_key="finish")
    domain.work_complete("codex", finish, session=worker)
    await dispatcher.ping_worker
    assert host.prepare_calls == 1 and not host.deliveries
    assert events(domain, item)[-1][0] == "team.message_native_ping_failed"
    assert not domain.pending_native_pings()
    if change == "grant":
        domain.config.principals["codex"].capabilities.append("session.input")
        fresh = TeamManager(domain.bridge)
        dispatcher.teams = fresh
        dispatcher.ping_worker = None
        fresh.work_complete("codex", finish, session=worker)
        assert not fresh.pending_native_pings() and dispatcher.ping_worker is None


@pytest.mark.parametrize("reason", ["self", "grant", "wrong"])
async def test_no_late_targeted_enrollment(domain, tmp_path, reason):
    dispatcher, host, origin = setup(domain, tmp_path)
    worker = origin if reason == "self" else issue(domain.store, "codex", "codex")[0]
    if reason == "wrong":
        origin = issue(domain.store, "codex", "codex")[0]
    caps = domain.config.principals["codex"].capabilities
    if reason == "grant":
        caps.remove("session.input")
    _, ref = accepted(domain, origin, worker)
    if reason == "grant":
        caps.append("session.input")
    domain.work_complete(
        "codex", TeamWorkComplete(**ref, result="done", idempotency_key="end"), session=worker
    )
    assert dispatcher.ping_worker is None and not host.prepare_calls
    assert not domain.store.db.execute("SELECT 1 FROM team_work_wakes").fetchone()


@pytest.mark.parametrize("revoke", ["sender_peer", "recipient_peer", "agent", "none"])
async def test_cross_principal_requires_both_peers_and_execution(domain, tmp_path, revoke):
    from kirabridge.bridge_core.config import AgentConfig, TeamWorkerConfig

    dispatcher, host, origin = setup(domain, tmp_path)
    cfg = domain.config
    cfg.principals["claude"] = policy = cfg.principals["local"].model_copy(deep=True)
    policy.agents = ["claude", "codex"]
    cfg.principals["codex"].message_peers.append("claude")
    cfg.agents["claude"] = AgentConfig(kind="claude_code")
    cfg.team.workers["claude"] = TeamWorkerConfig(
        agent="claude", cwd=policy.roots[0], execution_scope="separate_managed_session"
    )
    domain.store.db.execute("INSERT INTO team_members VALUES(?,'claude','worker',1)", (TEAM,))
    worker = issue(domain.store, "claude", "claude")[0]
    item = domain.delegate(
        "codex", work(team_id=TEAM, assignee="claude", assignee_session=worker), session=origin
    )
    ref = dict(team_id=TEAM, work_id=item["id"])
    domain.work_claim("claude", TeamWorkClaim(**ref, idempotency_key="claim"), session=worker)
    if revoke == "sender_peer":
        policy.message_peers.remove("codex")
    if revoke == "recipient_peer":
        cfg.principals["codex"].message_peers.remove("claude")
    if revoke == "agent":
        policy.agents.remove("codex")
    finish = TeamWorkComplete(**ref, result="PRIVATE", idempotency_key="finish")
    assert domain.work_complete("claude", finish, session=worker)["state"] == "completed"
    if revoke == "none":
        await dispatcher.ping_worker
        assert len(host.deliveries) == 1
    else:
        assert dispatcher.ping_worker is None and not host.prepare_calls


@pytest.mark.parametrize("uncertain", [False, True])
async def test_same_tick_returns_are_events_in_source_order(domain, tmp_path, uncertain):
    dispatcher, host, origin = setup(domain, tmp_path, uncertain=uncertain)
    worker = issue(domain.store, "codex", "codex")[0]
    item, ref = accepted(domain, origin, worker)
    for i, status in enumerate(("progress", "progress", "blocked")):
        report = TeamWorkProgress(**ref, status=status, summary="PRIVATE", idempotency_key=str(i))
        domain.work_progress("codex", report, session=worker)
        domain.work_progress("codex", report, session=worker)
    finish = TeamWorkComplete(**ref, result="PRIVATE", idempotency_key="done")
    domain.work_complete("codex", finish, session=worker)
    await dispatcher.ping_worker
    source = [
        r[0]
        for r in domain.store.db.execute(
            "SELECT seq FROM team_events WHERE object_id=? AND kind IN "
            "('team.work_progress','team.work_completed') ORDER BY seq",
            (item["id"],),
        )
    ]
    phases = ("started", "progress", "blocked", "completed")
    for (_, body, _), seq, phase in zip(host.deliveries, source, phases, strict=True):
        assert f"Reported event_seq={seq}: {phase}." in body
        assert "superseded" in body and "PRIVATE" not in body
    outcome = "unknown" if uncertain else "submitted"
    assert [
        m["event_seq"]
        for kind, m in events(domain, item)
        if kind == "team.message_native_ping_" + outcome
    ] == source
    fresh = TeamManager(domain.bridge)
    dispatcher.teams = fresh
    dispatcher.ping_worker = None
    fresh.work_complete("codex", finish, session=worker)
    assert dispatcher.ping_worker is None and not fresh.pending_native_pings()


@pytest.mark.parametrize("change", ["none", "target", "generation", "expired", "cancel"])
async def test_event_during_input_uses_same_writer_and_rechecks_route(
    domain, tmp_path, monkeypatch, change
):
    dispatcher, host, origin = setup(domain, tmp_path)
    worker = issue(domain.store, "codex", "codex")[0]
    item, ref = accepted(domain, origin, worker)
    entered, release = asyncio.Event(), asyncio.Event()
    deliver = host.deliver

    async def hold_first(*args):
        receipt = await deliver(*args)
        if len(host.deliveries) == 1:
            entered.set()
            await release.wait()
        return receipt

    monkeypatch.setattr(host, "deliver", hold_first)
    report = TeamWorkProgress(**ref, status="blocked", summary="PRIVATE", idempotency_key="block")
    domain.work_progress("codex", report, session=worker)
    owner = dispatcher.ping_worker
    await asyncio.wait_for(entered.wait(), 2)
    finish = TeamWorkComplete(**ref, result="done", idempotency_key="finish")
    domain.work_complete("codex", finish, session=worker)
    await asyncio.sleep(0)
    assert dispatcher.ping_worker is owner and host.prepare_calls == 1
    if change == "target":
        routes = domain.config.visible_handoffs
        routes.codex_return = routes.codex_return.model_copy(
            update={"host_session": issue(domain.store, "codex", "codex")[0]}
        )
    if change == "generation":
        domain.store.db.execute(
            "INSERT OR REPLACE INTO team_session_generations VALUES(?,'codex',42)", (TEAM,)
        )
    if change == "expired":
        dispatcher._fresh_pings[0]["fresh_until"] = 0
    if change == "cancel":
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert not dispatcher._fresh_pings
        assert events(domain, item)[-1][0] == "team.message_native_ping_unknown"
    else:
        release.set()
        await owner
    assert len(host.deliveries) == host.prepare_calls == (2 if change == "none" else 1)
    assert not domain.pending_native_pings()


async def test_blocker_before_first_step_is_not_start(domain, tmp_path):
    dispatcher, host, origin = setup(domain, tmp_path)
    worker = issue(domain.store, "codex", "codex")[0]
    item, ref = accepted(domain, origin, worker)
    for status in ("blocked", "progress"):
        update = TeamWorkProgress(**ref, status=status, summary="PRIVATE", idempotency_key=status)
        domain.work_progress("codex", update, session=worker)
        await dispatcher.ping_worker
    assert [m["state"] for k, m in events(domain, item) if k == "team.work_wake_requested"] == [
        "blocked",
        "started",
    ]
    assert len(host.deliveries) == 2


@pytest.mark.parametrize("platform", ["macos", "debian"])
@pytest.mark.parametrize(
    ("assigner", "with_coordinator"),
    [("codex", True), ("chatgpt", True), ("chatgpt", False)],
)
async def test_bound_chat_event_evidence(
    domain, tmp_path, monkeypatch, platform, assigner, with_coordinator
):
    import json

    from test_event_push import SECRET, URL, SimulatedHost

    from kirabridge import return_channel
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.event_push import EventError, EventJournal, EventPush
    from kirabridge.team_work_event_push import NAME

    monkeypatch.setattr(return_channel, "system", lambda: platform)
    dispatcher, coordinator, origin = setup(domain, tmp_path)
    if not with_coordinator:
        domain.store.db.execute("UPDATE teams SET coordinator='' WHERE id=?", (TEAM,))
        domain.store.db.execute(
            "UPDATE team_members SET role='worker' WHERE team_id=? AND principal='codex'", (TEAM,)
        )
        domain.store.db.execute("DELETE FROM team_coordinator_bindings WHERE team_id=?", (TEAM,))
        assert domain.coordinator_roles.binding(TEAM) is None
    chat_role = "observer" if assigner == "codex" else "worker"
    domain.store.db.execute(
        "INSERT INTO team_members VALUES(?, 'chatgpt', ?, 1)", (TEAM, chat_role)
    )
    worker = issue(domain.store, "codex", "codex")[0]
    from kirabridge import kira_wake

    monkeypatch.setattr("kirabridge.kiros_workspace._host_registry", lambda: None)
    kira_wake.set_agent_preference(domain.config, "codex", True)
    request = work(team_id=TEAM, assignee_session=worker, notify_chatgpt=True)
    item = domain.delegate(assigner, request, session=origin if assigner == "codex" else None)
    ref = dict(team_id=TEAM, work_id=item["id"])
    claim = TeamWorkClaim(**ref, idempotency_key="claim")

    def assert_unconfirmed():
        with pytest.raises(BridgeError) as error:
            domain.work_claim("codex", claim, session=worker)
        assert error.value.code == "team_chat_binding_unconfirmed"
        assert domain._work(item["id"])["state"] == "queued_manual"
        assert not domain.store.db.execute(
            "SELECT 1 FROM team_work_reporters WHERE work_id=?", (item["id"],)
        ).fetchone()
        assert not any(kind == "team.work_received" for kind, _ in events(domain, item))

    async def authorize(team, identifier):
        value = domain.work_get("chatgpt", team, identifier)
        return value if value.get("chatgpt_event_route_active") else None

    sender = SimulatedHost()
    sender.key = SECRET
    events_path = tmp_path / "events"
    journal = EventJournal(events_path)
    monkeypatch.setenv("KIRABRIDGE_CHAT_EVENTS_STATE", str(events_path))
    push = EventPush(
        journal, domain.config.state_path / "bridge.sqlite3", "chatgpt", sender, None, authorize
    )
    try:
        return_channel.sender_pulse(push)
        assert_unconfirmed()
        sub = await push.subscribe(
            NAME,
            dict(team_id=TEAM, task_id=item["id"]),
            dict(mode="webhook", url=URL, secret=SECRET),
        )
        sid = sub["id"]
        before = await push.work_status(sid)
        assert before["subscription_state"] == "active" and not before["events"]
        assert before["worker_session"] == worker and before["work_id"] == item["id"]
        assert before["callback_verified_at"] < before["expires_at"]
        target = "team-push:" + sid
        binding = return_channel.setting(journal.db, target)
        return_channel.save(journal.db, target, {**binding, "session": origin})
        assert_unconfirmed()
        return_channel.save(journal.db, target, binding)
        journal.db.execute("UPDATE subscriptions SET expires=0 WHERE id=?", (sid,))
        assert_unconfirmed()
        journal.db.execute(
            "UPDATE subscriptions SET expires=? WHERE id=?", (before["expires_at"], sid)
        )
        if assigner == "codex":
            domain.store.db.execute("UPDATE teams SET revision=revision+1 WHERE id=?", (TEAM,))
            assert_unconfirmed()
            domain.store.db.execute("UPDATE teams SET revision=revision-1 WHERE id=?", (TEAM,))
        accepted = domain.work_claim("codex", claim, session=worker)
        assert accepted["state"] == "accepted_manual"
        assert accepted["evidence"]["chat_subscription_id"] == sid
        assert not coordinator.deliveries
        for status in ("progress", "blocked"):
            report = TeamWorkProgress(**ref, status=status, summary="short", idempotency_key=status)
            domain.work_progress("codex", report, session=worker)
            domain.work_progress("codex", report, session=worker)
            if dispatcher.ping_worker is not None:
                await dispatcher.ping_worker
        domain.work_complete(
            "codex",
            TeamWorkComplete(**ref, result="PRIVATE", idempotency_key="done"),
            session=worker,
        )
        if dispatcher.ping_worker is not None:
            await dispatcher.ping_worker
        assert len(coordinator.deliveries) == (3 if assigner == "codex" else 0)
        for index in range(4):
            sender.timeout = index == 1
            assert await push.deliver_once()
        assert not await push.deliver_once()
        assert len(sender.calls) == 5
        assert len({json.loads(call[1])["eventId"] for call in sender.calls[1:]}) == 4
        evidence = await push.work_status(sid)
        rows = evidence["events"]
        assert [row["status"] for row in rows] == ["accepted", "progress", "blocked", "completed"]
        assert all(row["attempts"] == 1 and row["payload_received_at"] is None for row in rows)
        assert rows[1]["state"] == "unknown"
        assert len({row["event_seq"] for row in rows}) == 4
        final = json.loads(sender.calls[-1][1])
        assert final["data"]["host"] == platform
        assert "PRIVATE" not in str(final)
        token = final["data"]["receipt_token"]
        with pytest.raises(EventError, match="receipt_not_bound"):
            push.receipt(sid, rows[0]["event_id"], item["id"], token)
        push.receipt(sid, final["eventId"], item["id"], token)
        page = await push.work_status(sid, rows[2]["event_seq"])
        assert len(page["events"]) == 1 and page["events"][0]["payload_received_at"]
        assert not page["chat_ui_receipt_independently_verified"]
        assert token not in str(page) and URL not in str(page)
        monkeypatch.setattr(return_channel, "system", lambda: "other")
        with pytest.raises(EventError, match="subscription_denied"):
            await push.work_status(sid)
        monkeypatch.setattr(return_channel, "system", lambda: platform)
        push.db.execute("UPDATE subscriptions SET expires=0 WHERE id=?", (sid,))
        assert (await push.work_status(sid))["subscription_state"] == "expired"
        end(domain.store, origin if assigner == "codex" else worker)
        with pytest.raises(EventError, match="subscription_denied"):
            await push.work_status(sid)
    finally:
        journal.db.close()


async def test_debian_fixed_profile_keeps_exact_terminal_receipt(domain, tmp_path, monkeypatch):
    import json
    import sys
    from pathlib import Path

    from test_event_push import SECRET, URL, SimulatedHost

    from kirabridge import return_channel
    from kirabridge.agent_manager.full_access import bridge_server
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.event_push import EventJournal, EventPush
    from kirabridge.kiros_workspace import cli_arguments
    from kirabridge.session_identity import credential_path
    from kirabridge.team_manager import debian_launch
    from kirabridge.team_work_event_push import NAME

    host_session = pytest.importorskip("kiros.host_session")
    monkeypatch.setattr(return_channel, "system", lambda: "debian")
    monkeypatch.setattr(debian_launch, "system", lambda: "debian")
    setup(domain, tmp_path)
    domain.store.db.execute("INSERT INTO team_members VALUES(?, 'chatgpt', 'worker', 1)", (TEAM,))
    configured = domain.config.team.workers["codex"]
    configured.execution_scope = "separate_managed_session"
    profile = domain.config.agents["codex"]
    profile.executable = sys.executable
    profile.model = "fixed-approved-model"
    profile.bridge_tools = True
    monkeypatch.setattr(domain.config, "_source_path", str(tmp_path / "bridge.toml"))
    worker = issue(domain.store, "codex", "codex")[0]
    command = [
        str(Path(sys.executable).resolve()),
        *cli_arguments(
            "codex",
            profile.model,
            str(credential_path(domain.config.data_dir, worker)),
            bridge_server(domain.config._source_path, "codex"),
        ),
    ]
    generation = {
        "boot": "linux-boot-identity",
        "pid": 901,
        "birth": "12345",
        "ppid": 900,
        "tdev": 4,
    }
    origin = {
        "source": "launch",
        "team_id": "workspace",
        "member_id": "slot",
        "bridge_team_id": TEAM,
        "generation": "901-launch",
    }
    record = dict(
        id=worker,
        bridge_session=worker,
        owner="python",
        state="running",
        pid=901,
        generation="901-launch",
        cli="codex",
        team_id="workspace",
        member_id="slot",
        origin=origin,
        cwd=str(Path(configured.cwd).resolve()),
        command=command,
    )
    rows = [record]
    monkeypatch.setattr(host_session, "read_registry", lambda *, private: rows if private else [])

    def status(session, request, *, timeout, max_response_bytes, owner_pid):
        assert session == worker and request == {"action": "status"}
        assert timeout <= 0.5 and max_response_bytes <= 32768 and owner_pid == 900
        return record

    monkeypatch.setattr(host_session, "client_request", status)
    monkeypatch.setattr(
        debian_launch, "process_generation", lambda pid: generation if pid == 901 else None
    )
    actual_arguments = list(command)
    monkeypatch.setattr(debian_launch, "_running_arguments", lambda pid: actual_arguments)
    from kirabridge import kira_wake

    monkeypatch.setattr("kirabridge.kiros_workspace._host_registry", lambda: None)
    kira_wake.set_agent_preference(domain.config, "codex", True)
    request = work(team_id=TEAM, assignee_session=worker, notify_chatgpt=True)
    record["command"] = [command[0], "--model", "different-model", *command[3:]]
    with pytest.raises(BridgeError, match="fixed worker profile"):
        domain.delegate("chatgpt", request)
    record["command"] = command
    actual_arguments[2] = "model-overridden-by-wrapper"
    with pytest.raises(BridgeError, match="fixed worker profile"):
        domain.delegate("chatgpt", request)
    actual_arguments[2] = profile.model
    origin["bridge_team_id"] = "foreign-team"
    with pytest.raises(BridgeError, match="fixed worker profile"):
        domain.delegate("chatgpt", request)
    origin["bridge_team_id"] = TEAM
    item = domain.delegate("chatgpt", request)
    reference = dict(team_id=TEAM, work_id=item["id"])
    claim = TeamWorkClaim(**reference, idempotency_key="claim")

    async def authorize(team, identifier):
        value = domain.work_get("chatgpt", team, identifier)
        return value if value.get("chatgpt_event_route_active") else None

    events_path = tmp_path / "events"
    journal = EventJournal(events_path)
    monkeypatch.setenv("KIRABRIDGE_CHAT_EVENTS_STATE", str(events_path))
    sender = SimulatedHost()
    sender.key = SECRET
    push = EventPush(
        journal, domain.config.state_path / "bridge.sqlite3", "chatgpt", sender, None, authorize
    )
    try:
        return_channel.sender_pulse(push)
        sub = await push.subscribe(
            NAME,
            dict(team_id=TEAM, task_id=item["id"]),
            dict(mode="webhook", url=URL, secret=SECRET),
        )
        generation["birth"] = "12346"
        with pytest.raises(BridgeError, match="target does not match"):
            domain.work_claim("codex", claim, session=worker)
        generation["birth"] = "12345"
        accepted = domain.work_claim("codex", claim, session=worker)
        assert accepted["evidence"]["debian_launch_seal"]
        domain.work_progress(
            "codex",
            TeamWorkProgress(**reference, summary="started", idempotency_key="p"),
            session=worker,
        )
        domain.work_complete(
            "codex",
            TeamWorkComplete(**reference, result="done", idempotency_key="done"),
            session=worker,
        )
        # The owner closes the worker after completion. Its earlier pending
        # events must not inherit the authorization for the terminal report.
        rows.clear()
        end(domain.store, worker)
        lookup = domain.work_get("chatgpt", TEAM, item["id"])
        assert lookup["chatgpt_terminal_event"]["subscription_id"] == sub["id"]
        assert await push.deliver_once()
        assert await push.deliver_once()
        assert await push.deliver_once()
        assert not await push.deliver_once()
        calls = [json.loads(body)["data"] for _, body, _ in sender.calls[1:]]
        assert [(result["status"], result["event_seq"]) for result in calls] == [
            ("completed", lookup["chatgpt_terminal_event"]["event_seq"])
        ]
    finally:
        journal.db.close()
