from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from conftest import request
from pydantic import ValidationError
from test_mcp import http_bridge  # noqa: F401

from kirabridge.bridge_core.models import WriteInput
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.read_query import ReadQuery


async def test_selected_catalog_never_builds_unrequested_schemas(http_bridge, monkeypatch):  # noqa: F811
    _bridge, endpoint = http_bridge

    def unrequested(*args, **kwargs):
        raise AssertionError("Unrequested write schema must not be built")

    monkeypatch.setattr(WriteInput, "model_json_schema", unrequested)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        result = (
            await pool.call("local", "operation_catalog", {"operations": ["file.read"]})
        ).structuredContent
    assert set(result["operations"]) == {"file.read"}
    assert result["operations"]["file.read"]["arguments"]["properties"]["path"]
    assert result["selection"]["returned"] == ["file.read"]


async def test_catalog_selection_preserves_authorization_and_rejects_bad_names(http_bridge):  # noqa: F811
    bridge, endpoint = http_bridge
    bridge.config.principals["local"].capabilities.remove("file.write")
    async with MCPClientPool() as pool:
        await pool.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        result = (
            await pool.call(
                "local", "operation_catalog", {"operations": ["file.read", "file.write"]}
            )
        ).structuredContent
        assert "file.read" in result["operations"] and "file.write" not in result["operations"]
        for operations in [[], ["file.read"] * 2, ["unknown.operation"], ["file.read"] * 33]:
            result = (
                await pool.call("local", "operation_catalog", {"operations": operations})
            ).structuredContent
            assert result["error"]["code"] == "invalid_arguments"


async def test_catalog_overview_resolves_routes_without_schemas_or_terminal_reads(
    http_bridge,  # noqa: F811
    monkeypatch,
):
    bridge, endpoint = http_bridge
    policy = bridge.config.principals["local"]
    policy.permission_level = "full"
    policy.client_type = "chatgpt"
    policy.capabilities += ["session.inspect", "session.input", "terminal.execute"]
    observe_terminals = AsyncMock(side_effect=AssertionError("Overview must not read terminals"))
    monkeypatch.setattr(bridge.terminal_queries, "execute", observe_terminals)

    async with MCPClientPool() as pool:
        await pool.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        tools = {tool.name: tool for tool in await pool.list_tools("local")}
        assert "overview" in tools["operation_catalog"].inputSchema["properties"]

        async def catalog(**arguments):
            return (await pool.call("local", "operation_catalog", arguments)).structuredContent

        full = await catalog()
        with monkeypatch.context() as no_schemas:

            def unexpected_schema(*args, **kwargs):
                pytest.fail("Overview must not generate argument schemas")

            no_schemas.setattr(WriteInput, "model_json_schema", unexpected_schema)
            result = await catalog(overview=True)

        assert result["runtime_readiness"] == "not_probed"
        assert result["usable_for_input"] is False
        assert "terminal_observation" not in result["discovery"]
        assert result["discovery"]["revision"] == full["discovery"]["revision"]
        assert set(result["operations"]) == set(full["operations"])
        for name, row in result["operations"].items():
            assert "arguments" not in row
            assert row["route"]["tool"] in tools
            full_permission = full["operations"][name]["permission_decision"]
            assert row["permission_decision"] == {
                field: full_permission[field] for field in row["permission_decision"]
            }
        assert result["operations"]["terminal.visible"]["route"] == {"tool": "terminal_control"}
        assert result["operations"]["platform.status"]["availability"] == {"state": "not_probed"}

        limits = result["operations"]["file.read"]["read_query_limits"]
        assert limits == full["operations"]["file.read"]["read_query_limits"]
        assert limits["max_bytes"] == 65536 and limits["default_max_bytes"] == 32768
        assert limits["batch_shared_seconds"] == 12
        assert result["operations"]["terminal.visible"]["phase_seconds"]["native_admission"] == 240
        route = result["operations"]["file.read"]["route"]
        assert route == {"tool": "read_query", "arguments": {"query": {"operation": "file.read"}}}
        file = Path(policy.roots[0]) / "discovery.txt"
        file.write_text("discovery example", encoding="utf-8")
        read = await pool.call(
            "local", route["tool"], {"query": {**route["arguments"]["query"], "path": str(file)}}
        )
        assert read.structuredContent["text"] == "discovery example"
        assert not bridge.store.db.execute("SELECT 1 FROM tasks").fetchone()

        lookup = result["schema_lookup"]
        resolved = await pool.call(
            "local",
            lookup["tool"],
            {**lookup["arguments"], lookup["operation_names_argument"]: ["file.read"]},
        )
        schema = full["operations"]["file.read"]["arguments"]
        assert resolved.structuredContent["operations"]["file.read"]["arguments"] == schema

        policy.capabilities.remove("file.write")
        policy.permission_level = "ask"
        restricted = await catalog(overview=True, operations=["file.read", "file.write"])
        assert restricted["selection"]["returned"] == ["file.read"]
        assert restricted["discovery"]["revision"] != result["discovery"]["revision"]
        row = restricted["operations"]["file.read"]
        assert row["route"] == {
            "tool": "action_request",
            "arguments": {"request": {"operation": "file.read"}},
        }
        assert row["permission_decision"]["approval_required"]
        fallback = row["route"]
        value = request(
            fallback["arguments"]["request"]["operation"],
            {"path": str(file)},
            task_id="overview-fallback",
        )
        pending = (
            await pool.call("local", fallback["tool"], {"request": value.model_dump()})
        ).structuredContent
        assert pending["id"] == value.task_id and pending["state"] == "created"
        assert pending["approval_required"]
        assert (await catalog(overview=True, observe_terminals=True))["error"]["code"] == (
            "invalid_arguments"
        )
        invalid = await catalog(overview=True, compact=True, operations=["file.read"])
        assert invalid["error"]["code"] == "invalid_arguments"
    observe_terminals.assert_not_awaited()


async def test_cached_task_observation_combines_state_events_and_file_read(http_bridge):  # noqa: F811
    bridge, endpoint = http_bridge
    root = Path(bridge.config.principals["local"].roots[0])
    path = root / "observed.txt"
    path.write_text("one result")
    task = request("file.read", {"path": str(path)}, task_id="observation-contract")
    bridge.prepare("local", task)
    async with MCPClientPool() as pool:
        await pool.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        queries = [
            {"operation": "task.observe", "task_id": task.task_id, "wait_seconds": 18},
            {"operation": "file.read", "path": str(path)},
        ]
        result = (
            await pool.call(
                "local", "read_query", {"query": {"operation": "read.batch", "queries": queries}}
            )
        ).structuredContent
    observed = result["results"][0]["result"]
    assert observed["task"]["id"] == task.task_id
    assert observed["approval_required"] and observed["state"] == "created"
    assert observed["events"]["events"] and not observed["pending"]
    assert result["complete"] and result["results"][1]["result"]["text"] == "one result"
    assert bridge.store.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 1


@pytest.mark.parametrize(
    "query",
    [
        {"operation": "task.observe", "task_id": "one", "wait_seconds": float("nan")},
        {"operation": "task.observe", "task_id": "one", "wait_seconds": 19},
        {"operation": "task.observe", "task_id": "one", "events_after": True},
        {"operation": "task.observe", "task_id": "one", "path": "/no"},
        {"operation": "task.observe"},
        {"operation": "platform.status", "wait_seconds": 1},
        {"operation": "file.read", "path": "/no", "events_after": 1},
    ],
)
def test_observation_selectors_are_bounded_and_only_valid_for_task_observation(query):
    with pytest.raises(ValidationError):
        ReadQuery.model_validate(query)
