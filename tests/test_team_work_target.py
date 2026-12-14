"""Authenticated FastMCP argument validation and handlers, entirely in process."""

from types import SimpleNamespace

import pytest
from test_team_manager import domain as domain_fixture
from test_team_manager import work

from kirabridge.bridge_core.models import canonical, digest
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
    for principal in ("local", "codex", "grok"):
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
    a = issue(domain.store, "codex", "codex", launch_task_id="synthetic")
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
