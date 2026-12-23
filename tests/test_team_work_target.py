"""Authenticated FastMCP argument validation and handlers, entirely in process."""

from types import SimpleNamespace

import pytest
from test_team_manager import domain as domain_fixture
from test_team_manager import work

from kirabridge.bridge_core.config import AgentConfig, TeamWorkerConfig
from kirabridge.bridge_core.models import AgentToolGrant, canonical, digest
from kirabridge.mcp_gateway.server import create_server
from kirabridge.session_identity import HEADER, end, issue
from kirabridge.team_manager import TeamManager
from kirabridge.team_manager.models import TeamSessionClear

domain = domain_fixture
TEAM = "test-team"


@pytest.fixture
def gateway(domain, monkeypatch):
    # Manual Codex windows share a principal, never a session credential.
    domain.config.team.workers["codex"] = domain.config.team.workers["chatgpt"].model_copy()
    monkeypatch.setattr(domain.bridge, "teams", domain)
    tokens = {}
    domain.config.principals["claude"] = domain.config.principals["codex"].model_copy(deep=True)
    for principal in ("local", "codex", "grok", "claude"):
        policy = domain.config.principals[principal]
        policy.token_env = f"KB_FIXTURE_{principal.upper()}"
        tokens[principal] = principal + "-" + "x" * 40
        monkeypatch.setenv(policy.token_env, tokens[principal])
    server = create_server(domain.bridge, transport="http")

    async def call(tool, principal, payload, window=None):
        headers = {"authorization": "Bearer " + tokens[principal]}
        if window:
            headers[HEADER] = ":".join(window)
        ctx = SimpleNamespace(
            request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
        )
        handler = server._tool_manager.get_tool("team_work_" + tool)
        return await handler.run({"request": payload}, context=ctx)

    return call


def snapshot(domain):
    return {
        table: [tuple(row) for row in domain.store.db.execute(f"SELECT * FROM {table}")]
        for table in (
            "team_work",
            "team_work_targets",
            "team_work_reporters",
            "team_work_wakes",
            "team_operations",
            "team_events",
            "tasks",
        )
    }


def action(item, key, **extra):
    return dict(team_id=TEAM, work_id=item["id"], idempotency_key=key, **extra)


async def test_two_manual_targets_and_foreign_parent_retry(domain, gateway):
    a, b = [issue(domain.store, "codex", "codex") for _ in range(2)]
    items = []
    for sid, secret in (a, b):
        request = work(assignee_session=sid, idempotency_key=sid).model_dump()
        item = await gateway("create", "local", request)
        assert item["state"] == "queued_manual" and item["assignee_session"] == sid
        assert item["claimed"] is None and secret not in canonical(item)
        assert "worker_session" not in item["evidence"]
        assert await gateway("create", "local", request) == item
        items.append(item)
    first, second = items
    assert not snapshot(domain)["team_work_reporters"]
    assert not snapshot(domain)["tasks"]
    assert domain.claim(first["id"]) is None
    assert {
        i["assignee_session"] for i in domain.work_list("local", TEAM, compact=True)["work"]
    } == {a[0], b[0]}
    assert TeamManager(domain.bridge).work_get("codex", TEAM, first["id"]) == domain._work(
        first["id"]
    )
    child = work(assignee="chatgpt", parent_id=first["id"], idempotency_key="child").model_dump()
    before = snapshot(domain)
    for wrong in (b, None, (a[0], b[1])):
        result = await gateway("claim", "codex", action(first, "one"), wrong)
        assert result["error"]["code"] == "session_unauthorized"
    assert "error" in await gateway("create", "codex", child, b)
    assert "error" in await gateway("complete", "codex", action(first, "early", result="no"))
    conflict = await gateway("create", "local", dict(request, assignee_session=a[0]))
    assert conflict["error"]["code"] == "idempotency_conflict"
    assert snapshot(domain) == before

    for item, window, key in ((first, a, "one"), (second, b, "two")):
        receipt = await gateway("claim", "codex", action(item, key), window)
        assert receipt["evidence"]["worker_session"] == window[0]
        assert receipt["evidence"]["session_generation"] == 0
    before = snapshot(domain)
    assert "error" in await gateway("create", "codex", child, b)
    assert snapshot(domain) == before
    accepted = await gateway("create", "codex", child, a)
    assert accepted["parent_id"] == first["id"]
    before = snapshot(domain)
    assert "error" in await gateway("create", "codex", child, b)
    assert "error" in await gateway("progress", "codex", action(first, "p", summary="no"), b)
    assert "error" in await gateway("complete", "codex", action(first, "f", result="no"), b)
    assert snapshot(domain) == before
    for item, window in ((first, a), (second, b)):
        result = await gateway(
            "complete", "codex", action(item, "end-" + item["id"], result="ok"), window
        )
        assert result["state"] == "completed" and result["evidence"]["worker_session"] == window[0]


async def test_invalid_manual_target_never_creates_work(domain, gateway):
    foreign, _ = issue(domain.store, "local", "codex")
    automatic, _ = issue(domain.store, "grok", "grok")
    ended, _ = issue(domain.store, "codex", "codex")
    end(domain.store, ended)
    domain.wake.clear()
    before = snapshot(domain)
    for principal, sid in (
        ("codex", foreign),
        ("codex", ended),
        ("codex", "codex#999"),
        ("grok", automatic),
    ):
        payload = work(assignee=principal, assignee_session=sid).model_dump()
        response = await gateway("create", "local", payload)
        assert response["error"]["code"] == (
            "invalid_request" if principal == "grok" else "session_unauthorized"
        )
        assert snapshot(domain) == before
        assert not domain.wake.is_set()


@pytest.mark.parametrize("change", ["end", "clear", "archive", "replace"])
async def test_target_cannot_move_before_acceptance(domain, gateway, change):
    from test_team_work_progress import confirm_launch

    a = issue(domain.store, "codex", "codex", launch_task_id="synthetic")
    confirm_launch(domain.store, "synthetic")
    b = issue(domain.store, "codex", "codex")
    item = await gateway("create", "local", work(assignee_session=a[0]).model_dump())
    if change == "end":
        end(domain.store, a[0])
    elif change == "clear":
        domain.clear_session("codex", TeamSessionClear(team_id=TEAM, idempotency_key="reset"))
    elif change == "archive":
        domain.store.db.execute(
            "UPDATE host_session_launches SET archived_at=1 WHERE session_id=?", (a[0],)
        )
    else:
        domain.store.db.execute(
            "UPDATE host_session_launches SET process_generation='changed' WHERE session_id=?",
            (a[0],),
        )
    before = snapshot(domain)
    for window in (a, b, None):
        result = await gateway("claim", "codex", action(item, "claim"), window)
        assert result["error"]["code"] == "session_unauthorized"
    assert snapshot(domain) == before


async def test_unaddressed_legacy_hash_and_bound_parent(domain, gateway):
    a, b = [issue(domain.store, "codex", "codex") for _ in range(2)]
    payload = dict(
        team_id=TEAM,
        assignee="codex",
        title="Old",
        body="Old",
        parent_id=None,
        idempotency_key="legacy",
    )
    w = await gateway("create", "local", payload)
    assert "assignee_session" not in w
    stored = domain.store.db.execute(
        "SELECT request_hash FROM team_operations WHERE object_id=?", (w["id"],)
    ).fetchone()
    assert stored[0] == digest(payload)
    assert await gateway("create", "local", dict(payload, assignee_session=None)) == w
    assert (await gateway("claim", "codex", action(w, "accept"), b))["state"] == "accepted_manual"
    child = work(parent_id=w["id"], idempotency_key="child").model_dump()
    before = snapshot(domain)
    assert "error" in await gateway("create", "codex", child, a)
    assert snapshot(domain) == before
    assert (await gateway("create", "codex", child, b))["parent_id"] == w["id"]


def test_cli_target_preserves_downgrade_boundary(domain, gateway, monkeypatch, capsys):
    import json
    import sys
    from unittest.mock import AsyncMock, MagicMock

    from kirabridge import cli

    window = issue(domain.store, "codex", "codex")
    pool = MagicMock()
    pool.__aenter__.return_value = pool
    pool.connect = AsyncMock()

    async def invoke(peer, tool, args):
        assert tool == "team_work_create"
        result = await gateway("create", "local", args["request"])
        return SimpleNamespace(structuredContent=result)

    pool.call = AsyncMock(side_effect=invoke)
    monkeypatch.setattr("kirabridge.mcp_gateway.client.MCPClientPool", lambda **kw: pool)
    monkeypatch.setattr("kirabridge.local_runtime.peer", lambda *args: "fixture")
    monkeypatch.setattr(cli, "load_config", lambda *args: domain.config)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "kirabridge",
            "--principal",
            "local",
            "team",
            "assign",
            TEAM,
            "codex",
            "Review",
            "--assignee-session",
            window[0],
            "--key",
            "cli-target",
        ],
    )
    cli.main()
    item = json.loads(capsys.readouterr().out)
    assert item["assignee_session"] == window[0] and item["state"] == "queued_manual"
    # The previous reader only allows first claims against literal queued_manual.
    assert (
        domain.store.db.execute("SELECT state FROM team_work WHERE id=?", (item["id"],)).fetchone()[
            0
        ]
        == "queued_targeted"
    )


async def test_parent_retry_rechecks_generation(domain, gateway):
    window = issue(domain.store, "codex", "codex")
    root = await gateway("create", "local", work(assignee_session=window[0]).model_dump())
    assert (await gateway("claim", "codex", action(root, "take"), window))[
        "state"
    ] == "accepted_manual"
    child = work(assignee="chatgpt", parent_id=root["id"], idempotency_key="extend").model_dump()
    assert (await gateway("create", "codex", child, window))["parent_id"] == root["id"]
    domain.clear_session("codex", TeamSessionClear(team_id=TEAM, idempotency_key="clear"))
    before = snapshot(domain)
    for key in ("extend", "fresh"):
        result = await gateway("create", "codex", dict(child, idempotency_key=key), window)
        assert result["error"]["code"] == "session_unauthorized"
    assert snapshot(domain) == before


@pytest.mark.parametrize("targeted", [True, False])
async def test_ac9f33c8_manual_states_and_public_views(domain, gateway, targeted):
    window = issue(domain.store, "codex", "codex")
    payload = work().model_dump()
    if targeted:
        payload["assignee_session"] = window[0]
    item = await gateway("create", "local", payload)
    for phase in ("queued", "accepted"):
        if phase == "accepted":
            item = await gateway("claim", "codex", action(item, "claim"), window)
            await gateway("progress", "codex", action(item, "step", summary="Working"), window)
        raw = domain.store.db.execute(
            "SELECT state FROM team_work WHERE id=?", (item["id"],)
        ).fetchone()[0]
        # ac9f33c8 work_claim and work_complete check these literals without a session.
        assert (raw == "queued_manual") == (not targeted and phase == "queued")
        assert (raw in {"queued_manual", "accepted_manual"}) == (not targeted)
        public = phase + "_manual"
        assert item["state"] == public
        assert domain.context("local", TEAM)["work"][0]["state"] == public
        assert domain.work_list("local", TEAM)["work"][0]["state"] == public
        compact = domain.work_list("local", TEAM, compact=True)["work"][0]
        assert compact["state"] == public
        if phase == "accepted":
            assert compact["progress"]["summary"] == "Working"
        entry = domain.bridge.queues.get("local", "team-work", item["id"])
        assert entry["state"] == entry["execution_state"] == entry["detail"]["state"] == public
    completed = await gateway("complete", "codex", action(item, "done", result="ok"), window)
    assert completed["state"] == "completed"


def configure_cli(domain, name):
    policy = domain.config.principals[name]
    if name == "claude":
        domain.store.db.execute(
            "INSERT INTO team_members VALUES(?,?,?,?)", (TEAM, name, "worker", 1)
        )
    policy.agents = [name]
    domain.config.agents[name] = AgentConfig(kind="codex" if name == "codex" else "claude_code")
    domain.config.team.workers[name] = TeamWorkerConfig(
        agent=name,
        cwd=policy.roots[0],
        execution_scope="existing_native_codex_root"
        if name == "codex"
        else "separate_managed_session",
    )
    domain.wake.clear()
    return issue(domain.store, name, name), issue(domain.store, name, name)


def assert_no_dispatch(domain, item):
    assert not domain.pending() and not domain.inflight()
    assert domain.claim(item["id"]) is None
    assert not domain.wake.is_set()
    assert not domain.store.db.execute("SELECT 1 FROM tasks").fetchone()
    assert not domain.store.db.execute("SELECT 1 FROM completion_notices").fetchone()
    assert not domain.store.db.execute("SELECT 1 FROM team_work_wakes").fetchone()
    assert domain._work(item["id"])["core_task_id"] is None


@pytest.mark.parametrize("name", ["codex", "claude"])
async def test_manual_cli_on_automatic_profile(domain, gateway, name):
    first, other = configure_cli(domain, name)
    mismatched = issue(domain.store, name, "claude" if name == "codex" else "codex")
    foreign = issue(domain.store, "local", name)
    payload = work(assignee=name, assignee_session=first[0]).model_dump()
    before = snapshot(domain)
    for sid in (mismatched[0], foreign[0], name + "#999"):
        assert "error" in await gateway("create", "local", dict(payload, assignee_session=sid))
        assert snapshot(domain) == before
    item = await gateway("create", "local", payload)
    assert item["state"] == "queued_manual" and item["assignee_session"] == first[0]
    assert item["assignee_availability"]["route"] == "manual_session"
    assert await gateway("create", "local", payload) == item
    assert_no_dispatch(domain, item)
    for tool, data in (
        ("claim", action(item, "accept")),
        ("progress", action(item, "step", summary="Working")),
        ("complete", action(item, "done", result="ok")),
    ):
        before = snapshot(domain)
        for window in (None, other, (first[0], other[1])):
            assert "error" in await gateway(tool, name, data, window)
            assert snapshot(domain) == before
        receipt = await gateway(tool, name, data, first)
        assert await gateway(tool, name, data, first) == receipt
        proof = receipt if tool == "progress" else receipt["evidence"]
        assert proof["worker_session"] == first[0] and proof["session_generation"] == 0
        assert first[1] not in canonical(receipt)
        detail = domain.work_get("local", TEAM, item["id"])
        if tool != "progress":
            assert "progress_evidence" not in detail
        else:
            assert detail["progress_evidence"] == {
                "seq": receipt["progress"]["seq"],
                "status": "progress",
                "principal": name,
                "worker_session": first[0],
                "session_generation": 0,
            }
            assert (
                domain.work_list("local", TEAM, compact=True)["work"][0]["progress"]["summary"]
                == "Working"
            )
        assert_no_dispatch(domain, item)
    # The same worker without a target still goes exclusively to the dispatcher.
    plain = await gateway(
        "create", "local", work(assignee=name, idempotency_key="auto").model_dump()
    )
    assert plain["state"] == "queued" and domain.pending()[0]["id"] == plain["id"]
    assert "error" in await gateway("claim", name, action(plain, "no"), first)
    assert "error" in await gateway("complete", name, action(plain, "no", result="no"), first)
    assert domain.claim(plain["id"])["state"] == "dispatching"
    assert domain.claim(plain["id"]) is None


@pytest.mark.parametrize("name", ["codex", "claude"])
async def test_cli_target_rechecks_profile_authority_and_parent(domain, gateway, name):
    from mcp.server.fastmcp.exceptions import ToolError

    from kirabridge.capability_routing.router import WorkerRouting

    window, sibling = configure_cli(domain, name)
    policy = domain.config.principals[name]
    worker = domain.config.team.workers[name]
    profile = domain.config.agents[name]
    payload = work(assignee=name, assignee_session=window[0]).model_dump()
    before = snapshot(domain)
    for extra in (
        {"model": "override"},
        {"routing": {}},
        {"local_tools": True},
        {"execution_scope": "separate_managed_session"},
        {"agent": "other"},
    ):
        with pytest.raises(ToolError, match="extra_forbidden"):
            await gateway("create", "local", {**payload, **extra})
        assert snapshot(domain) == before
    for obj, field, value in (
        (policy, "agents", []),
        (policy, "approval_mode", "manual"),
        *(
            (policy, "capabilities", [c for c in policy.capabilities if c != cap])
            for cap in ("team.read", "team.write", "agent.execute")
        ),
        (worker, "local_tools", True),
        (worker, "mcp_grants", [AgentToolGrant(tool="bridge_epoch")]),
        (worker, "mcp_operations", ["file.read"]),
        (worker, "mcp_read_roots", ["/synthetic"]),
        (
            worker,
            "routing",
            WorkerRouting(workload="implementation", effort="medium", model="pinned"),
        ),
        (worker, "execution_scope", "existing_visible_terminal"),
        (profile, "kind", "openrouter_api"),
        (profile, "model", "pinned"),
    ):
        old = getattr(obj, field)
        setattr(obj, field, value)
        before = snapshot(domain)
        assert "error" in await gateway("create", "local", payload), field
        assert snapshot(domain) == before
        setattr(obj, field, old)

    item = await gateway("create", "local", payload)
    claim = action(item, "accept")
    old_cwd = worker.cwd
    worker.cwd = "/changed"
    before = snapshot(domain)
    assert "error" in await gateway("claim", name, claim, window)
    assert snapshot(domain) == before
    worker.cwd = old_cwd
    assert (await gateway("claim", name, claim, window))["state"] == "accepted_manual"
    child = work(assignee="chatgpt", parent_id=item["id"], idempotency_key="child").model_dump()
    assert "error" in await gateway("create", name, child, sibling)
    assert (await gateway("create", name, child, window))["parent_id"] == item["id"]
    for obj, field, value in (
        (worker, "agent", None),
        (worker, "cwd", "/new"),
        (worker, "execution_scope", "existing_visible_terminal"),
        (profile, "executable", "/changed"),
        (profile, "model", "new"),
        (policy, "agents", []),
        (policy, "capabilities", [c for c in policy.capabilities if c != "team.read"]),
    ):
        old = getattr(obj, field)
        setattr(obj, field, value)
        before = snapshot(domain)
        for tool, data in (
            ("claim", claim),
            ("progress", action(item, "p", summary="step")),
            ("complete", action(item, "f", result="done")),
            ("create", child),
        ):
            assert "error" in await gateway(tool, name, data, window), (field, tool)
            assert snapshot(domain) == before
        setattr(obj, field, old)
    domain.clear_session(name, TeamSessionClear(team_id=TEAM, idempotency_key="reset"))
    before = snapshot(domain)
    for tool, data in (
        ("claim", claim),
        ("progress", action(item, "p", summary="step")),
        ("complete", action(item, "f", result="done")),
        ("create", child),
    ):
        assert "error" in await gateway(tool, name, data, window)
        assert snapshot(domain) == before


async def test_target_availability_never_borrows_a_sibling_receipt(domain, gateway):
    a, b = [issue(domain.store, "codex", "codex") for _ in range(2)]
    first = await gateway("create", "local", work(assignee_session=a[0]).model_dump())
    await gateway("claim", "codex", action(first, "accept-a"), a)
    assert domain.get("local", TEAM)["members"]["codex"]["availability"]["reason"] == (
        "authenticated_receipt_observed"
    )
    domain.wake.clear()
    domain.config.team.coordinator_resume = True
    payload = work(assignee_session=b[0], idempotency_key="target-b").model_dump()
    item = await gateway("create", "local", payload)
    assert item["assignee_session"] == b[0]
    assert item["assignee_availability"] == {
        "route": "manual_session",
        "status": "unknown",
        "reason": "session_bound_delivery_unverified",
        "usable_for_input": False,
    }
    assert_no_dispatch(domain, item)
    accepted = await gateway("claim", "codex", action(item, "accept-b"), b)
    assert accepted["evidence"]["worker_session"] == b[0]
    before = snapshot(domain)
    retry = await gateway("create", "local", payload)
    assert retry["assignee_availability"] == item["assignee_availability"]
    assert retry["evidence"] == accepted["evidence"]
    assert snapshot(domain) == before
    result = await gateway("complete", "codex", action(item, "finish-b", result="ok"), b)
    assert result["state"] == "completed"
    assert_no_dispatch(domain, item)
