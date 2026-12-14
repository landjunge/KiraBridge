"""One authenticated MCP call binds the sender before any team write, even on retry."""

import json
from types import SimpleNamespace

import pytest
from jsonschema import validate
from mcp.server.fastmcp.exceptions import ToolError
from test_team_coordinator_roles import handoff, record, setup_team
from test_team_manager import domain as domain_fixture
from test_team_manager import work

from kirabridge.mcp_gateway.server import create_server
from kirabridge.session_identity import HEADER, end, issue

domain = domain_fixture


@pytest.fixture
def gateway(domain, monkeypatch):
    monkeypatch.setattr(domain.bridge, "teams", domain)
    for name in ("local", "grok"):
        env = "KB_SENDER_" + name.upper()
        domain.config.principals[name].token_env = env
        monkeypatch.setenv(env, name * 12)
    return create_server(domain.bridge, transport="http")


def context(window=None, actor="local"):
    headers = {"authorization": "Bearer " + actor * 12}
    if window is not None:
        headers[HEADER] = ":".join(window)
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(headers=headers))
    )


@pytest.mark.parametrize("with_session", [True, False])
async def test_sender_checked_before_all_five_writes_and_retries(domain, gateway, with_session):
    setup_team(domain, coordinator="codex")
    record(domain, "codex")
    record(domain, "grok")
    window = issue(domain.store, "local", "codex") if with_session else None
    sibling = issue(domain.store, "local", "codex") if with_session else None
    ctx = context(window)
    tools = gateway._tool_manager
    identity = await tools.get_tool("session_whoami").run({}, context=ctx)
    assert identity["team_expected_sender_v1"] is True
    sender = {key: identity[key] for key in ("principal", "session")}
    assert sender == {"principal": "local", "session": window[0] if window else None}
    db = domain.store.db

    async def write(name, payload):
        tool = tools.get_tool(name)
        args = {"request": payload, "expected_sender": sender}
        validate(args, tool.parameters)
        domain.wake.clear()
        before = db.total_changes
        wrong = [
            (ctx, dict(sender, principal="grok")),
            (ctx, dict(sender, session=None if window else "codex#1")),
            (context(actor="grok"), sender),
        ]
        if window:
            wrong.extend(
                [
                    (context(), sender),
                    (context(sibling), sender),
                    (context((window[0], sibling[1])), sender),
                ]
            )
        for changed_ctx, expected in wrong:
            denied = await tool.run(dict(args, expected_sender=expected), context=changed_ctx)
            assert denied["error"]["code"] == "session_unauthorized"
            assert db.total_changes == before and not domain.wake.is_set()
        result = await tool.run(args, context=ctx)
        assert not result.get("error"), result
        domain.wake.clear()
        before = db.total_changes
        # The sender guard is transport metadata. Both calls reuse the original key.
        assert await tool.run({"request": payload}, context=ctx) == result
        assert await tool.run(args, context=ctx) == result
        denied = await tool.run(dict(args, expected_sender=wrong[0][1]), context=ctx)
        assert denied["error"]["code"] == "session_unauthorized"
        assert db.total_changes == before and not domain.wake.is_set()
        return result

    item = await write("team_work_create", work(assignee="local").model_dump())
    base = {"team_id": item["team_id"], "work_id": item["id"]}
    claim = await write("team_work_claim", dict(base, idempotency_key="claim"))
    assert claim["state"] == "accepted_manual"
    progress = await write("team_work_progress", dict(base, summary="step", idempotency_key="step"))
    assert progress["worker_session"] == sender["session"]
    done = await write("team_work_complete", dict(base, result="ok", idempotency_key="done"))
    assert done["state"] == "completed"
    offer = await write("team_coordinator_handoff", handoff(domain).model_dump())
    assert offer["state"] == "pending"
    if window:
        end(domain.store, window[0])
        before = db.total_changes
        stale = await tools.get_tool("team_work_create").run(
            {"request": work(idempotency_key="stale").model_dump(), "expected_sender": sender},
            context=ctx,
        )
        assert stale["error"]["code"] == "session_unauthorized"
        assert db.total_changes == before


async def test_sender_is_optional_but_strict_and_never_grants_rights(domain, gateway):
    valid = {"principal": "local", "session": None}
    ctx = context()
    tool = gateway._tool_manager.get_tool("team_work_create")
    payload = work(assignee="local").model_dump()
    before = domain.store.db.total_changes
    for invalid in (
        None,
        {},
        [],
        json.dumps(valid),
        {"principal": "local"},
        {"session": None},
        dict(valid, key="unused"),
        dict(valid, team_expected_sender_v1=True),
        dict(valid, session=False),
        dict(valid, session=1),
        dict(valid, principal=7),
        dict(valid, session=""),
        dict(valid, session="codex#0"),
    ):
        with pytest.raises(ToolError):
            await tool.run({"request": payload, "expected_sender": invalid}, context=ctx)
    with pytest.raises(ToolError):
        await tool.run({"request": dict(payload, expected_sender=valid)}, context=ctx)
    domain.config.principals["local"].capabilities.remove("team.write")
    refused = await tool.run({"request": payload, "expected_sender": valid}, context=ctx)
    assert refused["error"]["code"] == "forbidden"
    assert domain.store.db.total_changes == before


async def test_sender_catalog(gateway):
    schemas = {
        tool.name: tool.inputSchema
        for tool in await gateway.list_tools()
        if "expected_sender" in tool.inputSchema.get("properties", {})
    }
    assert set(schemas) == {
        "team_work_create",
        "team_work_claim",
        "team_work_progress",
        "team_work_complete",
        "team_coordinator_handoff",
    }
    for schema in schemas.values():
        assert schema["required"] == ["request"]
        sender = schema["$defs"]["ExpectedSender"]
        assert set(sender["required"]) == {"principal", "session"}
        assert sender["additionalProperties"] is False
