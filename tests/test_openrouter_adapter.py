from __future__ import annotations

import json
import sqlite3
import subprocess
import time
import tomllib
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError

from kirabridge.agent_manager import openrouter_credentials
from kirabridge.agent_manager.openrouter import OpenRouterAdapter, ScopedCredentials
from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import AgentInput, BridgeError, TaskRequest, UncertainExecution
from kirabridge.mcp_gateway.agent_policy import AgentTaskPolicy
from kirabridge.mcp_gateway.server import create_server
from kirabridge.model_router import CredentialIdentity, CredentialStatus
from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL


def _config(**kwargs):
    values = {
        "kind": "openrouter_api",
        "model": OPENROUTER_DEFAULT_MODEL,
        "api_key_env": "OPENROUTER_API_KEY",
        "openrouter_credential_source": "environment",
    }
    values.update(kwargs)
    return AgentConfig(
        **values,
    )


def _args(**kwargs):
    return AgentInput(
        agent="openrouter",
        prompt="Return the word synthetic.",
        cwd="/tmp",
        timeout=15,
        **kwargs,
    )


async def _callback(_):
    return None


def _mock_client(monkeypatch, handler):
    original = httpx.AsyncClient
    transport = httpx.MockTransport(handler)

    def client(*args, **kwargs):
        return original(*args, transport=transport, **kwargs)

    monkeypatch.setattr("kirabridge.agent_manager.openrouter.httpx.AsyncClient", client)


def _tollgate_catalog_reader(model, *, input_price="0.0498", output_price="0.1992", stale=False):
    class Reader:
        async def read_openrouter(self, model_ids):
            assert model_ids == [model]
            return {
                "schema": "kirabridge.tollgate-model-catalog.v1",
                "source": "tollgate",
                "status": "available",
                "contract": "tollgate.kiros.v1",
                "provider": "openrouter",
                "models": [
                    {
                        "provider": "openrouter",
                        "model": model,
                        "prices": [
                            {
                                "component": "input",
                                "amount": input_price,
                                "currency": "USD",
                                "unit": "1M_tokens",
                                "status": "official",
                            },
                            {
                                "component": "output",
                                "amount": output_price,
                                "currency": "USD",
                                "unit": "1M_tokens",
                                "status": "official",
                            },
                        ],
                    }
                ],
                "catalog_revision": {"epoch": "synthetic", "revision": 7},
                "sync": {"synced": True, "stale_warning": stale},
            }

    return Reader()


async def test_free_text_request_uses_only_pinned_free_models_and_no_tools(monkeypatch):
    secret = "synthetic-request-key"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    observed = {}

    def handler(request):
        observed["headers"] = request.headers
        observed["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "req-synthetic",
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [
                    {
                        "message": {"content": "synthetic", "role": "assistant"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 2, "cost": 0},
            },
        )

    _mock_client(monkeypatch, handler)
    events = []

    result = await OpenRouterAdapter().execute(
        {},
        _args(),
        _config(),
        [],
        lambda value: _record(events, value),
        lambda value: _record(events, value),
    )

    assert result["success"] is True
    assert result["text"] == "synthetic"
    assert observed["headers"]["Authorization"] == f"Bearer {secret}"
    assert observed["body"]["models"] == [
        OPENROUTER_DEFAULT_MODEL,
    ]
    assert observed["body"]["max_tokens"] == 1024
    assert observed["body"]["provider"] == {
        "allow_fallbacks": False,
        "max_price": {"prompt": 0, "completion": 0},
    }
    assert observed["body"]["usage"] == {"include": True}
    assert "tools" not in observed["body"]
    assert result["evidence"]["tools_enabled"] is False
    assert result["evidence"]["provider_request_count"] == 1
    assert result["evidence"]["reported_cost_usd"] == "0"
    assert secret not in json.dumps(result)
    assert secret not in json.dumps(events)
    assert [row["event"] for row in events] == [
        "provider_request_prepared",
        "provider_request_attempted",
        "provider_request_accepted",
    ]


def _named_routes():
    return tomllib.loads(
        f"""
        [openrouter_credential_routes."{OPENROUTER_DEFAULT_MODEL}"]
        sources = [
            {{ reference = "4allpass:personal", fallback_on = ["revoked"] }},
            {{ reference = "env:OPENROUTER_API_KEY_TEAM" }}
        ]
        """
    )


def _scoped_catalogue():
    catalog = _tollgate_catalog_reader(OPENROUTER_DEFAULT_MODEL, input_price="0", output_price="0")

    async def read_provider(provider, model_ids):
        assert provider == "openrouter"
        result = await catalog.read_openrouter(model_ids)
        result["models"][0]["capabilities"] = ["text"]
        return result

    return SimpleNamespace(read_provider=read_provider)


@pytest.mark.parametrize("echo", [False, True])
async def test_named_route_uses_exact_fallback_at_openrouter_effect_point(monkeypatch, echo):
    key = "synthetic-team-key"
    monkeypatch.setenv("OPENROUTER_API_KEY_TEAM", key)
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-legacy-key")
    task = {"id": "test-authenticated-task"}
    identity = CredentialIdentity("test-agent-1", "codex#13")
    checks = []

    def status(reference, provider, model, observed):
        assert (provider, model, observed) == ("openrouter", OPENROUTER_DEFAULT_MODEL, identity)
        checks.append(reference)
        return (
            CredentialStatus.REVOKED
            if reference == "4allpass:personal"
            else CredentialStatus.AVAILABLE
        )

    def handler(request):
        assert request.headers["Authorization"] == f"Bearer {key}"
        body = json.loads(request.content)
        assert body["models"] == [OPENROUTER_DEFAULT_MODEL]
        assert body["provider"] == {
            "allow_fallbacks": False,
            "max_price": {"prompt": 0, "completion": 0},
        }
        return httpx.Response(
            200,
            json={
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [
                    {
                        "message": {"content": key if echo else "done"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    _mock_client(monkeypatch, handler)
    adapter = OpenRouterAdapter(
        model_catalog_reader=_scoped_catalogue(),
        scoped_credentials=ScopedCredentials(
            lambda candidate: identity if candidate is task else None, status
        ),
    )
    config = _config(**_named_routes())
    events = []
    if echo:
        with pytest.raises(UncertainExecution, match="unsafe response"):
            await adapter.execute(
                task, _args(), config, [], lambda value: _record(events, value), _callback
            )
    else:
        result = await adapter.execute(
            task, _args(), config, [], lambda value: _record(events, value), _callback
        )
        assert result["text"] == "done"
        assert key not in json.dumps(result)
    assert checks == [
        "4allpass:personal",
        "env:OPENROUTER_API_KEY_TEAM",
        "env:OPENROUTER_API_KEY_TEAM",
        "env:OPENROUTER_API_KEY_TEAM",
    ]
    assert key not in json.dumps(events)


async def test_configured_route_without_authoritative_identity_stops_before_transport(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-legacy-key")
    _mock_client(monkeypatch, lambda _: pytest.fail("A scoped route fell back to the legacy key"))
    adapter = OpenRouterAdapter(model_catalog_reader=_scoped_catalogue())
    with pytest.raises(BridgeError) as error:
        await adapter.execute(
            {"agent_id": "untrusted", "session_id": "codex#13"},
            _args(),
            _config(**_named_routes()),
            [],
            _callback,
            _callback,
        )
    assert error.value.code == "credential_scope_unconfirmed"


@pytest.mark.parametrize("empty", [False, True])
async def test_scope_revocation_never_uses_another_account_at_dispatch(monkeypatch, empty):
    _mock_client(monkeypatch, lambda _: pytest.fail("A revoked route reached its provider"))
    checks = []
    identity = CredentialIdentity("test-agent-1", "codex#13")

    def status(reference, *_):
        checks.append(reference)
        return CredentialStatus.AVAILABLE if len(checks) == 1 else CredentialStatus.REVOKED

    config = _config(
        openrouter_credential_routes={}
        if empty
        else _named_routes()["openrouter_credential_routes"]
    )
    adapter = OpenRouterAdapter(
        model_catalog_reader=_scoped_catalogue(),
        scoped_credentials=ScopedCredentials(lambda _: identity, status),
    )
    with pytest.raises(BridgeError) as error:
        await adapter.execute({}, _args(), config, [], _callback, _callback)
    assert error.value.code == (
        "credential_route_unavailable" if empty else "credential_scope_unconfirmed"
    )
    assert checks == ([] if empty else ["4allpass:personal", "4allpass:personal"])


async def test_scope_revocation_during_key_read_stops_before_transport(monkeypatch):
    _mock_client(monkeypatch, lambda _: pytest.fail("A revoked route reached its provider"))
    identity = CredentialIdentity("test-agent-1", "codex#13")

    with closing(sqlite3.connect(":memory:")) as grants:
        grants.execute("CREATE TABLE grant_state (active INTEGER)")
        grants.execute("INSERT INTO grant_state VALUES (1)")
        material_reads = []

        async def material(reference, *_):
            assert reference == "4allpass:personal"
            material_reads.append(reference)
            grants.execute("UPDATE grant_state SET active=0")
            return "synthetic-vault-key"

        def status(*_):
            if grants.execute("SELECT active FROM grant_state").fetchone()[0]:
                return CredentialStatus.AVAILABLE
            return CredentialStatus.REVOKED

        adapter = OpenRouterAdapter(
            model_catalog_reader=_scoped_catalogue(),
            scoped_credentials=ScopedCredentials(lambda _: identity, status, material),
        )
        with pytest.raises(BridgeError) as error:
            await adapter.execute({}, _args(), _config(**_named_routes()), [], _callback, _callback)
        assert error.value.code == "credential_scope_unconfirmed"
        assert material_reads == ["4allpass:personal"]


def test_exact_named_keychain_lookup_has_no_implicit_opencode_fallback(monkeypatch):
    accounts = []

    def missing(*, account):
        accounts.append(account)
        raise BridgeError("agent_auth", "Unavailable")

    monkeypatch.setattr(openrouter_credentials, "keychain_credential", missing)
    monkeypatch.setattr(
        openrouter_credentials,
        "opencode_credential",
        lambda: pytest.fail("A named Keychain credential tried another store"),
    )
    with pytest.raises(BridgeError):
        openrouter_credentials.exact_local_credential("macos_keychain:team-b")
    assert accounts == ["team-b"]


async def _record(events, value):
    events.append(value)


async def test_openrouter_task_tool_grants_are_rejected(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-key")
    with pytest.raises(BridgeError, match="MCP profile is not configured"):
        await OpenRouterAdapter().execute(
            {},
            _args(mcp_operations=["file.read"]),
            _config(),
            [],
            _callback,
            _callback,
        )


def _function_response(name="task_request", arguments='{"request":{}}', *, call_id="call_1"):
    return {
        "id": "req-tool",
        "model": OPENROUTER_DEFAULT_MODEL,
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": arguments},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {"prompt_tokens": 20, "completion_tokens": 5, "cost": 0},
    }


def _tool_enabled_config(**overrides):
    values = {
        "bridge_tools": True,
        "allow_local_tools": True,
        "openrouter_mcp_tools": ["task_request"],
        "openrouter_mcp_operations": ["file.write"],
    }
    values.update(overrides)
    return _config(**values)


def _fake_task_proxy(monkeypatch, tool_result=None, error=None, *, tool_name="task_request"):
    observed = {"calls": [], "server_options": None, "disconnected": False}

    class Pool:
        def __init__(self, **kwargs):
            observed["pool_options"] = kwargs

        async def connect(self, peer):
            observed["peer"] = peer

        async def list_tools(self, peer_id):
            assert peer_id == "kirabridge-openrouter-task"
            return [
                SimpleNamespace(
                    name=tool_name,
                    description="Use one explicitly scoped KiraBridge tool",
                    inputSchema={"type": "object", "properties": {}},
                )
            ]

        async def call(self, peer_id, name, arguments, *, task_id=None):
            observed["calls"].append((peer_id, name, arguments, task_id))
            if error:
                raise error
            return tool_result or SimpleNamespace(
                isError=False,
                structuredContent={"accepted": True, "task_id": "child_1"},
                content=[],
            )

        async def disconnect(self, peer_id):
            observed["disconnected"] = True

    @contextmanager
    def scope(*args, **kwargs):
        observed["server_options"] = kwargs
        yield {"command": "/python", "args": ["-m", "kirabridge.cli", "connect"], "env": []}

    monkeypatch.setattr("kirabridge.agent_manager.openrouter.MCPClientPool", Pool)
    monkeypatch.setattr("kirabridge.agent_manager.openrouter.task_server", scope)
    return observed


async def test_free_response_with_a_reported_charge_never_dispatches_tools(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    proxy = _fake_task_proxy(monkeypatch)
    response = _function_response()
    response["usage"]["cost"] = "0.001"
    _mock_client(monkeypatch, lambda _: httpx.Response(200, json=response))
    with pytest.raises(UncertainExecution) as refusal:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "test", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            _tool_enabled_config(),
            ["/tmp"],
            _callback,
            _callback,
        )
    assert refusal.value.code == "provider_free_price_mismatch"
    assert proxy["calls"] == [] and proxy["disconnected"]


async def test_openrouter_tool_round_trip_uses_filtered_task_proxy(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    args_object = {"request": {"task_id": "child_1", "parent_id": "task_1"}}
    calls = 0
    observed_requests = []

    def handler(request):
        nonlocal calls
        calls += 1
        body = json.loads(request.content)
        observed_requests.append(body)
        if calls == 1:
            return httpx.Response(200, json=_function_response(arguments=json.dumps(args_object)))
        assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == json.dumps(
            args_object, separators=(",", ":")
        )
        assert body["messages"][3]["role"] == "tool"
        return httpx.Response(
            200,
            json={
                "id": "req-final",
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [
                    {
                        "message": {"content": "wrote the file", "role": "assistant"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 4, "cost": 0},
            },
        )

    _mock_client(monkeypatch, handler)
    proxy = _fake_task_proxy(monkeypatch)
    args = _args(local_tools=True, mcp_operations=["file.write"])
    task = {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}}
    result = await OpenRouterAdapter(bridge_config=object()).execute(
        task, args, _tool_enabled_config(), ["/tmp"], _callback, _callback
    )
    assert result["success"]
    assert result["text"] == "wrote the file"
    assert result["evidence"]["tool_call_count"] == 1
    assert result["evidence"]["provider_request_count"] == 2
    assert observed_requests[0]["tools"][0]["function"]["name"] == "task_request"
    # The model is told the working directory and this task as the parent of writes.
    guide, user = observed_requests[0]["messages"][:2]
    assert guide["role"] == "system" and user["role"] == "user"
    assert "Working directory: /tmp." in guide["content"]
    assert '"parent_id": "task_1"' in guide["content"]
    assert "read_query" not in guide["content"]  # not in this task's tool catalog
    assert "file.write" in guide["content"] and "file.read" not in guide["content"]
    assert observed_requests[0]["parallel_tool_calls"] is False
    assert proxy["server_options"]["operator_tools"] == ["task_request"]
    assert proxy["server_options"]["operator_operations"] == ["file.write"]
    assert proxy["calls"] == [("kirabridge-openrouter-task", "task_request", args_object, "task_1")]
    assert proxy["disconnected"]


async def test_openrouter_catalog_curates_the_canonical_read_query(bridge):
    tools = await create_server(bridge).list_tools()
    canonical = next(tool for tool in tools if tool.name == "read_query")
    assert len(canonical.description.encode()) > 2048

    (definition,) = OpenRouterAdapter._openai_tools([canonical])
    exported = definition["function"]
    assert exported["name"] == canonical.name
    assert exported["parameters"] == canonical.inputSchema
    assert len(exported["description"].encode()) <= 2048
    assert "file.read or file.list" in exported["description"]
    assert "native.read" not in exported["description"]

    other = canonical.model_copy(update={"name": "another_tool"})
    with pytest.raises(BridgeError, match="MCP tool schema is invalid"):
        OpenRouterAdapter._openai_tools([other])


async def test_openrouter_tool_loop_supports_authorized_read_query(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-read-key")
    query = {"query": {"operation": "file.read", "path": "/tmp/source.py"}}
    calls = 0

    def handler(_request):
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(
                200,
                json=_function_response("read_query", json.dumps(query)),
            )
        return httpx.Response(
            200,
            json={
                "id": "read-final",
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [
                    {
                        "message": {"content": "read completed", "role": "assistant"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 3},
            },
        )

    _mock_client(monkeypatch, handler)
    proxy = _fake_task_proxy(monkeypatch, tool_name="read_query")
    config = _tool_enabled_config(
        allow_local_tools=False,
        openrouter_mcp_tools=["read_query"],
        openrouter_mcp_operations=["file.read"],
    )
    result = await OpenRouterAdapter(bridge_config=object()).execute(
        {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
        _args(mcp_operations=["file.read"]),
        config,
        ["/tmp"],
        _callback,
        _callback,
    )
    assert result["success"]
    assert result["evidence"]["tool_call_count"] == 1
    assert proxy["calls"][0][1:3] == ("read_query", query)


@pytest.mark.parametrize(
    ("name", "arguments", "max_calls", "expected_code"),
    [
        ("terminal_execute", "{}", 8, "provider_protocol"),
        ("task_request", "{bad-json", 8, "provider_protocol"),
        ("task_request", "[]", 8, "provider_protocol"),
    ],
)
async def test_openrouter_malformed_or_ungranted_calls_never_dispatch(
    monkeypatch, name, arguments, max_calls, expected_code
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    _mock_client(
        monkeypatch, lambda _: httpx.Response(200, json=_function_response(name, arguments))
    )
    proxy = _fake_task_proxy(monkeypatch)
    config = _tool_enabled_config(openrouter_max_tool_calls=max_calls)
    with pytest.raises(UncertainExecution) as exc:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            config,
            ["/tmp"],
            _callback,
            _callback,
        )
    assert exc.value.code == expected_code
    assert proxy["calls"] == []


async def test_openrouter_tool_call_budget_rejects_batch_before_dispatch(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    response = _function_response()
    response["choices"][0]["message"]["tool_calls"].append(
        {
            "id": "call_2",
            "type": "function",
            "function": {"name": "task_request", "arguments": "{}"},
        }
    )
    _mock_client(monkeypatch, lambda _: httpx.Response(200, json=response))
    proxy = _fake_task_proxy(monkeypatch)
    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            _tool_enabled_config(openrouter_max_tool_calls=1),
            ["/tmp"],
            _callback,
            _callback,
        )
    assert exc.value.code == "provider_tool_call_budget"
    assert proxy["calls"] == []


async def test_openrouter_tool_turn_budget_rejects_before_first_dispatch(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    _mock_client(monkeypatch, lambda _: httpx.Response(200, json=_function_response()))
    proxy = _fake_task_proxy(monkeypatch)
    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            _tool_enabled_config(openrouter_max_turns=1),
            ["/tmp"],
            _callback,
            _callback,
        )
    assert exc.value.code == "provider_tool_turn_budget"
    assert proxy["calls"] == []


async def test_openrouter_oversized_tool_result_is_terminal_and_not_replayed(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    request_count = 0

    def handler(_request):
        nonlocal request_count
        request_count += 1
        return httpx.Response(200, json=_function_response())

    _mock_client(monkeypatch, handler)
    result = SimpleNamespace(isError=False, structuredContent={"payload": "x" * 2048}, content=[])
    proxy = _fake_task_proxy(monkeypatch, tool_result=result)
    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            _tool_enabled_config(openrouter_max_tool_result_bytes=1024),
            ["/tmp"],
            _callback,
            _callback,
        )
    assert exc.value.code == "provider_tool_result"
    assert request_count == 1
    assert len(proxy["calls"]) == 1


async def test_openrouter_unknown_mcp_mutation_is_never_replayed(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-tool-key")
    provider_requests = []

    def provider(_):
        provider_requests.append("request")
        return httpx.Response(200, json=_function_response())

    _mock_client(monkeypatch, provider)
    proxy = _fake_task_proxy(monkeypatch, error=UncertainExecution("peer_unknown", "unknown"))
    with pytest.raises(UncertainExecution) as exc:
        await OpenRouterAdapter(bridge_config=object()).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            _tool_enabled_config(),
            ["/tmp"],
            _callback,
            _callback,
        )
    assert exc.value.code == "peer_unknown"
    assert len(proxy["calls"]) == 1
    assert len(provider_requests) == 1


async def test_openrouter_task_server_policy_binds_task_owner_args_cwd_and_read_only():
    from kirabridge.agent_manager.qwen_mcp import task_server
    from kirabridge.bridge_core.config import Config

    bridge_config = Config()
    bridge_config._source_path = "/tmp/openrouter-test-config.toml"
    principal = bridge_config.principals["local"]
    principal.capabilities = ["bridge.health", "task.read", "file.write"]
    principal.roots = [str(Path("/tmp").resolve())]
    bridge_config.agents["openrouter"] = _tool_enabled_config(sandbox_mode="workspace-write")
    args = _args(local_tools=True, mcp_operations=["file.write"])
    args.cwd = str(Path("/tmp").resolve())
    task = {
        "id": "bound_task",
        "principal": "local",
        "state": "running",
        "operation": "agent.execute",
        "args": args.model_dump(),
    }
    with task_server(
        bridge_config,
        task,
        args,
        30,
        operator_tools=bridge_config.agents["openrouter"].openrouter_mcp_tools,
        operator_operations=bridge_config.agents["openrouter"].openrouter_mcp_operations,
        operator_read_roots=[],
        max_calls=1,
        prefix="openrouter-test",
    ) as spec:
        policy_path = spec["args"][-1]
        policy = AgentTaskPolicy.load(policy_path, "local")
        assert policy.tools == ["task_request"]
        assert policy.operations == ["file.write"]
        assert policy.read_only is False
        assert policy.full_access is False
        policy.validate_task(task)
        with pytest.raises(BridgeError):
            policy.validate_task({**task, "principal": "foreign"})
        changed = {**task, "args": {**task["args"], "cwd": "/tmp/elsewhere"}}
        with pytest.raises(BridgeError):
            policy.validate_task(changed)
        expired = policy.model_copy(update={"expires_at": time.time() - 1})
        with pytest.raises(BridgeError):
            expired.validate_task(task)
        outside_child = TaskRequest(
            task_id="child_outside",
            idempotency_key="child_outside",
            parent_id="bound_task",
            operation="file.write",
            arguments={"path": "/etc/kirabridge-outside", "text": "synthetic"},
        )
        with pytest.raises(BridgeError, match="outside task cwd"):
            policy._child({"request": outside_child.model_dump()})
        shell_child = outside_child.model_copy(
            update={
                "task_id": "child_shell",
                "idempotency_key": "child_shell",
                "operation": "terminal.execute",
            }
        )
        with pytest.raises(BridgeError, match="outside the task operation grant"):
            policy._child({"request": shell_child.model_dump()})
        connection = SimpleNamespace(
            call_tool=lambda *_args: None,
        )

        async def owner_task(_name, _arguments):
            return SimpleNamespace(isError=False, structuredContent=task)

        connection.call_tool = owner_task
        definition = SimpleNamespace(name="task_request", annotations=None)
        good_request = TaskRequest(
            task_id="child_good",
            idempotency_key="child_good",
            parent_id="bound_task",
            operation="file.write",
            arguments={"path": str(Path(args.cwd) / "in-scope"), "text": "synthetic"},
        ).model_dump()
        more_request = TaskRequest(
            task_id="child_more",
            idempotency_key="child_more",
            parent_id="bound_task",
            operation="file.write",
            arguments={"path": str(Path(args.cwd) / "in-scope-2"), "text": "synthetic"},
        ).model_dump()
        await policy.authorize(
            connection,
            "task_request",
            {"request": good_request},
            definition=definition,
        )
        with pytest.raises(BridgeError, match="call budget"):
            await policy.authorize(
                connection,
                "task_request",
                {"request": more_request},
                definition=definition,
            )

    read_only_args = _args(local_tools=False, mcp_operations=["file.write"])
    read_only_task = {**task, "args": read_only_args.model_dump()}
    with pytest.raises(BridgeError, match="existing principal grant"):
        with task_server(
            bridge_config,
            read_only_task,
            read_only_args,
            30,
            operator_tools=["task_request"],
            operator_operations=["file.write"],
            operator_read_roots=[],
            max_calls=1,
        ):
            pytest.fail("read-only task must not receive a write operation")


@pytest.mark.parametrize("authorized_turns", [0, 1, 2])
async def test_paid_openrouter_loop_uses_tollgate_prices_each_turn(monkeypatch, authorized_turns):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-paid-key")
    api_calls = []

    def handler(request):
        assert request.method == "POST"
        body = json.loads(request.content)
        api_calls.append(body)
        response = (
            _function_response(arguments='{"request":{"task_id":"child_1"}}')
            if len(api_calls) == 1
            else {
                "id": "paid-final",
                "model": "deepseek/deepseek-v4.1-flash",
                "choices": [
                    {"message": {"content": "done", "role": "assistant"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 20, "completion_tokens": 3, "cost": "0.0000001"},
            }
        )
        response["model"] = "deepseek/deepseek-v4.1-flash"
        return httpx.Response(200, json=response)

    _mock_client(monkeypatch, handler)
    proxy = _fake_task_proxy(monkeypatch)
    config = _tool_enabled_config(
        model="deepseek/deepseek-v4.1-flash",
        openrouter_fallback_models=[],
        openrouter_allow_paid=True,
        openrouter_max_output_tokens=16,
        openrouter_max_turns=2,
        # Room for the tool guide that names cwd and the parent task.
        openrouter_paid_max_prompt_bytes=4096,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_cost_usd=Decimal("0.001"),
    )
    reservations = []
    quotes = []

    async def dispatch(
        *, task, model, turn, quote_usd, request_hash, credential_identity, selected_reference, send
    ):
        assert task["id"] == "task_1"
        assert model == "deepseek/deepseek-v4.1-flash"
        assert quote_usd > 0 and len(request_hash) == 64
        assert credential_identity is selected_reference is None
        assert turn == len(api_calls)
        reservations.append(turn)
        quotes.append(quote_usd)
        if turn >= authorized_turns:
            raise BridgeError("provider_paid_budget", "Synthetic TollGate denial")
        return await send("env:OPENROUTER_API_KEY")

    async def execute():
        return await OpenRouterAdapter(
            bridge_config=object(),
            model_catalog_reader=_tollgate_catalog_reader(
                "deepseek/deepseek-v4.1-flash",
                input_price="0.04",
                output_price="0.18",
            ),
            paid_dispatcher=dispatch if authorized_turns else None,
        ).execute(
            {"id": "task_1", "principal": "local", "args": {"agent": "openrouter", "cwd": "/tmp"}},
            _args(local_tools=True, mcp_operations=["file.write"]),
            config,
            ["/tmp"],
            _callback,
            _callback,
        )

    if authorized_turns < 2:
        with pytest.raises(BridgeError) as error:
            await execute()
        assert error.value.code == (
            "tollgate_required" if not authorized_turns else "provider_paid_budget"
        )
        assert len(api_calls) == authorized_turns
        assert reservations == ([0, 1] if authorized_turns else [])
        return

    result = await execute()
    assert reservations == [0, 1]
    assert result["success"]
    assert len(api_calls) == 2
    assert all(body["models"] == ["deepseek/deepseek-v4.1-flash"] for body in api_calls)
    assert all(body["provider"]["allow_fallbacks"] is False for body in api_calls)
    assert all(
        body["provider"]["max_price"] == {"prompt": 0.04, "completion": 0.18} for body in api_calls
    )
    for body, quote in zip(api_calls, quotes, strict=True):
        request_bytes = len(
            json.dumps(
                {"messages": body["messages"], "tools": body.get("tools", [])},
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode()
        )
        assert quote == (
            Decimal(request_bytes + 64) * Decimal("0.04")
            + Decimal(body["max_tokens"]) * Decimal("0.18")
        ) / Decimal(1_000_000)
    assert result["evidence"]["reported_cost_usd"] == "1E-7"
    assert result["evidence"]["paid_cost_upper_bound_usd"] is not None
    assert result["evidence"]["tollgate_catalog_revision"] == {
        "epoch": "synthetic",
        "revision": 7,
    }
    assert len(proxy["calls"]) == 1


def test_paid_model_requires_explicit_opt_in_and_bounded_prompt_output_cost():
    with pytest.raises(ValidationError):
        AgentConfig(
            kind="openrouter_api",
            executable="/absolute/path/opencode",
            model="deepseek/deepseek-v4.1-flash",
            openrouter_credential_source="environment",
        )

    config = AgentConfig(
        kind="openrouter_api",
        model="deepseek/deepseek-v4.1-flash",
        openrouter_fallback_models=[],
        api_key_env="OPENROUTER_API_KEY",
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_max_output_tokens=50,
        openrouter_paid_max_prompt_bytes=100,
        openrouter_paid_max_output_tokens=50,
        openrouter_paid_max_cost_usd=Decimal("0.00001"),
    )
    assert config.openrouter_allow_paid is True
    with pytest.raises(ValidationError, match="explicitly reviewed set"):
        AgentConfig(
            kind="openrouter_api",
            model="vendor/arbitrary-paid-model",
            api_key_env="OPENROUTER_API_KEY",
            openrouter_credential_source="environment",
            openrouter_allow_paid=True,
            openrouter_max_output_tokens=50,
            openrouter_paid_max_prompt_bytes=100,
            openrouter_paid_max_output_tokens=50,
            openrouter_paid_max_cost_usd=Decimal("0.00001"),
        )


def test_openrouter_config_defaults_free_and_omits_settings_for_other_agents():
    config = AgentConfig(kind="openrouter_api", executable="/absolute/path/opencode")
    assert config.openrouter_credential_source == "environment"
    assert config.model == OPENROUTER_DEFAULT_MODEL
    assert config.openrouter_fallback_models == ["baidu/ernie-5.5-flash-preview:free"]
    assert config.openrouter_allow_paid is False
    config_dump = config.model_dump()
    assert config_dump["api_key_env"] == "OPENROUTER_API_KEY"
    assert not any(key.lower() in {"api_key", "credential_value"} for key in config_dump)
    assert not any(
        key.startswith("openrouter_") for key in AgentConfig(kind="grok_api").model_dump()
    )


def test_openrouter_api_key_environment_name_is_fixed():
    with pytest.raises(ValidationError, match="OPENROUTER_API_KEY"):
        AgentConfig(
            kind="openrouter_api",
            api_key_env="OTHER_SECRET",
            openrouter_credential_source="environment",
        )


@pytest.mark.parametrize(
    "values",
    [
        {"openrouter_mcp_tools": ["terminal_execute"], "bridge_tools": True},
        {"openrouter_mcp_operations": ["terminal.execute"], "bridge_tools": True},
        {"openrouter_mcp_tools": ["task_request"]},
    ],
)
def test_openrouter_tool_profile_rejects_shell_or_unwired_tools(values):
    with pytest.raises(ValidationError):
        AgentConfig(kind="openrouter_api", **values)


@pytest.mark.parametrize("response_body", [[], "not-an-object", 42, None])
async def test_malformed_json_200_is_sanitized_protocol_error(monkeypatch, response_body):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-malformed-key")
    _mock_client(monkeypatch, lambda _: httpx.Response(200, json=response_body))
    with pytest.raises(UncertainExecution) as exc:
        await OpenRouterAdapter().execute({}, _args(), _config(), [], _callback, _callback)
    assert getattr(exc.value, "code", None) == "provider_protocol"


def test_keychain_reader_is_exact_and_never_prints_secret(monkeypatch):
    secret = "synthetic-keychain-secret"
    observed = {}
    monkeypatch.setattr(openrouter_credentials.sys, "platform", "darwin")

    def run(argv, **kwargs):
        observed.update(argv=argv, kwargs=kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=(secret + "\n").encode())

    monkeypatch.setattr(openrouter_credentials.subprocess, "run", run)
    assert openrouter_credentials.keychain_credential() == secret
    assert observed["argv"] == [
        "/usr/bin/security",
        "find-generic-password",
        "-s",
        "KiraBridge.OpenRouter",
        "-a",
        "openrouter",
        "-w",
    ]
    assert observed["kwargs"]["stdout"] == subprocess.PIPE
    assert secret not in repr(observed)


def test_keychain_import_uses_native_hidden_tty_prompt_without_secret_argv(monkeypatch):
    seen = {}
    monkeypatch.setattr(openrouter_credentials.sys, "platform", "darwin")

    class TTY:
        def isatty(self):
            return True

    monkeypatch.setattr(openrouter_credentials.sys, "stdin", TTY())
    monkeypatch.setattr(openrouter_credentials.sys, "stdout", TTY())

    def run(argv, **kwargs):
        seen.update(argv=argv, kwargs=kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(openrouter_credentials.subprocess, "run", run)
    assert openrouter_credentials.import_from_hidden_tty() is True
    assert seen["argv"][-1] == "-w"
    assert seen["kwargs"]["stdin"] is None
    assert seen["kwargs"]["stderr"] is None
    assert not any("synthetic" in str(arg) for arg in seen["argv"])


def test_keychain_status_checks_presence_without_reading_value(monkeypatch):
    seen = {}
    monkeypatch.setattr(openrouter_credentials.sys, "platform", "darwin")

    def run(argv, **kwargs):
        seen.update(argv=argv, kwargs=kwargs)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(openrouter_credentials.subprocess, "run", run)
    assert openrouter_credentials.keychain_status() is True
    assert "-w" not in seen["argv"]
    assert seen["kwargs"]["stdout"] == subprocess.DEVNULL
    assert seen["kwargs"]["stderr"] == subprocess.DEVNULL


def _write_opencode_auth(path, secret):
    path.write_text(json.dumps({"openrouter": {"type": "api", "key": secret}}))
    path.chmod(0o600)


def test_keychain_credential_is_preferred_over_opencode(monkeypatch):
    monkeypatch.setattr(openrouter_credentials, "keychain_credential", lambda: "synthetic-keychain")
    monkeypatch.setattr(
        openrouter_credentials,
        "_opencode_credential",
        lambda: pytest.fail("OpenCode fallback should not be read when Keychain succeeds"),
    )
    assert openrouter_credentials.keychain_or_opencode_credential() == "synthetic-keychain"


def test_opencode_credential_is_fallback_for_keychain_keychain_source(tmp_path, monkeypatch):
    path = tmp_path / "auth.json"
    _write_opencode_auth(path, "synthetic-opencode-key")
    monkeypatch.setattr(openrouter_credentials, "_opencode_auth_path", lambda: path)
    monkeypatch.setattr(
        openrouter_credentials,
        "keychain_credential",
        lambda: (_ for _ in ()).throw(BridgeError("agent_auth", "unavailable")),
    )
    assert openrouter_credentials.keychain_or_opencode_credential() == "synthetic-opencode-key"


def test_opencode_fallback_status_reports_presence_only(tmp_path, monkeypatch):
    path = tmp_path / "auth.json"
    _write_opencode_auth(path, "synthetic-status-key")
    monkeypatch.setattr(openrouter_credentials, "_opencode_auth_path", lambda: path)
    monkeypatch.setattr(
        openrouter_credentials,
        "keychain_status",
        lambda: (_ for _ in ()).throw(BridgeError("agent_auth", "unavailable")),
    )
    assert openrouter_credentials.credential_status() is True


@pytest.mark.parametrize("mode", [0o644, 0o600])
def test_opencode_credential_rejects_unsafe_file(tmp_path, monkeypatch, mode):
    path = tmp_path / "auth.json"
    _write_opencode_auth(path, "synthetic-unsafe-key")
    if mode == 0o600:
        link = tmp_path / "auth-link.json"
        link.symlink_to(path)
        path = link
    else:
        path.chmod(mode)
    monkeypatch.setattr(openrouter_credentials, "_opencode_auth_path", lambda: path)
    monkeypatch.setattr(
        openrouter_credentials,
        "keychain_credential",
        lambda: (_ for _ in ()).throw(BridgeError("agent_auth", "unavailable")),
    )
    with pytest.raises(BridgeError, match="credential is unavailable"):
        openrouter_credentials.keychain_or_opencode_credential()


async def test_agent_manager_routes_openrouter_api_without_visible_terminal(tmp_path):
    from kirabridge.agent_manager import AgentManager
    from kirabridge.bridge_core.config import Config
    from kirabridge.terminal_manager import TerminalManager

    manager = AgentManager(Config(), TerminalManager())
    manager.config.visible_handoffs.enabled = True
    manager.config.agents["openrouter"] = _config()

    class Visible:
        called = False

        async def execute(self, *args, **kwargs):
            self.called = True
            raise AssertionError("OpenRouter API must not use a visible terminal")

    class Adapter:
        interface_version = "1"

        async def execute(self, task, args, config, roots, running, progress):
            return {"success": True, "text": "ok", "evidence": {"adapter": "openrouter_api"}}

    visible = Visible()
    manager.visible_handoffs = visible
    manager.adapters["openrouter_api"] = Adapter()
    principal = SimpleNamespace(
        agents=["openrouter"], permission_level=None, roots=[str(tmp_path)], capabilities=[]
    )
    result = await manager.execute(
        {"id": "task-openrouter", "principal": "local"},
        AgentInput(agent="openrouter", prompt="hello", cwd=str(tmp_path), timeout=1),
        principal,
        AsyncMock(),
        AsyncMock(),
    )
    assert result["text"] == "ok"
    assert visible.called is False


async def test_paid_cost_guard_checks_tollgate_metadata_before_chat_request(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.method)
        assert "Authorization" not in request.headers
        return httpx.Response(500)

    _mock_client(monkeypatch, handler)
    config = AgentConfig(
        kind="openrouter_api",
        model="deepseek/deepseek-v4.1-flash",
        openrouter_fallback_models=[],
        api_key_env="OPENROUTER_API_KEY",
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_max_output_tokens=50,
        openrouter_paid_max_prompt_bytes=100,
        openrouter_paid_max_output_tokens=50,
        openrouter_paid_max_cost_usd=Decimal("0.00001"),
    )

    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter(
            model_catalog_reader=_tollgate_catalog_reader(
                "deepseek/deepseek-v4.1-flash",
                input_price="1.0",
                output_price="1.0",
            )
        ).execute({}, _args(), config, [], _callback, _callback)
    assert exc.value.code == "provider_paid_budget"
    assert calls == []


async def test_paid_request_fails_closed_when_tollgate_catalog_is_missing_or_stale(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-paid-key")
    calls = []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(500)

    _mock_client(monkeypatch, handler)
    config = AgentConfig(
        kind="openrouter_api",
        model="deepseek/deepseek-v4.1-flash",
        openrouter_fallback_models=[],
        api_key_env="OPENROUTER_API_KEY",
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_max_output_tokens=50,
        openrouter_paid_max_prompt_bytes=100,
        openrouter_paid_max_output_tokens=50,
        openrouter_paid_max_cost_usd=Decimal("0.01"),
    )

    with pytest.raises(BridgeError) as missing:
        await OpenRouterAdapter().execute({}, _args(), config, [], _callback, _callback)
    assert missing.value.code == "provider_metadata"
    from types import SimpleNamespace

    model = config.model
    reader = _tollgate_catalog_reader(model)
    good = await reader.read_openrouter([model])
    corrupt_snapshots = (
        {**good, "sync": {"synced": True, "stale_warning": True}},
        {**good, "sync": {"synced": False, "stale_warning": False}},
        {**good, "catalog_revision": {"epoch": "synthetic", "revision": 0}},
        {**good, "models": good["models"] * 2},
        {**good, "provider": "anthropic"},
    )
    for catalog in corrupt_snapshots:

        async def read(_, catalog=catalog):
            return catalog

        with pytest.raises(BridgeError) as refused:
            await OpenRouterAdapter(
                model_catalog_reader=SimpleNamespace(read_openrouter=read),
            ).execute({}, _args(), config, [], _callback, _callback)
        assert refused.value.code == "provider_metadata"
    assert calls == []


@pytest.mark.parametrize(
    "input_price,output_price",
    [
        ("0.0501", "0.1992"),
        ("0.0498", "0.2001"),
    ],
)
async def test_paid_price_above_the_per_million_ceiling_is_refused_before_chat(
    monkeypatch, input_price, output_price
):
    """TollGate prices are per 1M tokens; the approved ceiling remains in KiraBridge."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-paid-key")
    calls = []

    def handler(request):
        calls.append(request.method)
        return httpx.Response(500)

    _mock_client(monkeypatch, handler)
    config = AgentConfig(
        kind="openrouter_api",
        model="deepseek/deepseek-v4.1-flash",
        openrouter_fallback_models=[],
        api_key_env="OPENROUTER_API_KEY",
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_max_output_tokens=50,
        openrouter_paid_max_prompt_bytes=100,
        openrouter_paid_max_output_tokens=50,
        openrouter_paid_max_cost_usd=Decimal("10"),
    )

    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter(
            model_catalog_reader=_tollgate_catalog_reader(
                "deepseek/deepseek-v4.1-flash",
                input_price=input_price,
                output_price=output_price,
            )
        ).execute({}, _args(), config, [], _callback, _callback)
    assert exc.value.code == "provider_paid_budget"
    assert calls == []


async def test_provider_error_body_and_key_are_never_returned(monkeypatch):
    secret = "synthetic-api-key-never-echo"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)

    def handler(request):
        return httpx.Response(429, json={"error": secret})

    _mock_client(monkeypatch, handler)
    with pytest.raises(BridgeError) as exc:
        await OpenRouterAdapter().execute({}, _args(), _config(), [], _callback, _callback)
    assert exc.value.code == "provider_rejected"
    assert exc.value.provider_error["category"] == "rate_limit"
    assert secret not in str(exc.value)
    assert secret not in repr(exc.value.provider_error)


async def test_request_model_is_chosen_from_the_reviewed_list(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-key")
    observed = {}

    def handler(request):
        observed["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "id": "req-synthetic",
                "model": "baidu/ernie-5.5-flash-preview:free",
                "choices": [
                    {"message": {"content": "ok", "role": "assistant"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1, "cost": 0},
            },
        )

    _mock_client(monkeypatch, handler)
    chosen = "baidu/ernie-5.5-flash-preview:free"
    result = await OpenRouterAdapter().execute(
        {}, _args(model=chosen), _config(), [], _callback, _callback
    )
    assert result["success"] is True
    # Explicit selection always sends just the chosen model.
    assert observed["body"]["models"] == [chosen]


@pytest.mark.parametrize(
    ("model", "code"),
    [
        ("deepseek/deepseek-v4.1-flash", "Paid OpenRouter models are disabled"),
        ("openai/gpt-unknown", "not explicitly enabled"),
    ],
)
async def test_request_model_outside_the_allowed_route_is_refused(monkeypatch, model, code):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-key")
    with pytest.raises(BridgeError, match=code):
        await OpenRouterAdapter().execute(
            {}, _args(model=model), _config(), [], _callback, _callback
        )


def test_request_model_is_omitted_from_the_request_digest_when_unset():
    assert "model" not in _args().model_dump()
    assert _args(model=OPENROUTER_DEFAULT_MODEL).model_dump()["model"] == OPENROUTER_DEFAULT_MODEL


def test_tool_guide_names_reads_through_task_request_without_read_query():
    from kirabridge.agent_manager.openrouter import tool_guide

    args = _args(mcp_operations=["file.read", "file.list"])
    text = tool_guide({"id": "task_9"}, args, {"task_request", "task_get"})
    assert "Working directory: /tmp." in text
    assert '"parent_id": "task_9"' in text
    assert "file.read, file.list" in text and "file.write" not in text
    assert "task_get" in text and "read_query" not in text
    assert "read_query" in tool_guide({"id": "t"}, args, {"read_query"})


@pytest.mark.parametrize("reported", [None, "baidu/ernie-5.5-flash-preview:free"])
async def test_exact_model_mismatch_stops_without_retry(monkeypatch, reported):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-only")
    observed = []

    def handler(request):
        observed.append(json.loads(request.content)["models"])
        return httpx.Response(
            200,
            json={
                "model": reported,
                "choices": [{"message": {"content": "untrusted"}, "finish_reason": "stop"}],
            },
        )

    _mock_client(monkeypatch, handler)
    with pytest.raises(UncertainExecution) as error:
        await OpenRouterAdapter().execute(
            {}, _args(model=OPENROUTER_DEFAULT_MODEL), _config(), [], _callback, _callback
        )
    assert error.value.code == "provider_model_unconfirmed"
    assert observed == [[OPENROUTER_DEFAULT_MODEL]]


async def test_auto_free_filters_before_transport_and_pin_wins(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-only")
    config = _config(openrouter_auto_free=True)
    other = config.openrouter_fallback_models[0]
    catalog = await _tollgate_catalog_reader(
        config.model, input_price="1", output_price="0"
    ).read_openrouter([config.model])
    catalog["models"][0]["capabilities"] = ["text"]
    second = await _tollgate_catalog_reader(
        other, input_price="0", output_price="0"
    ).read_openrouter([other])
    second["models"][0]["capabilities"] = ["text"]
    catalog["models"].extend(second["models"])
    reader = SimpleNamespace(read_provider=AsyncMock(return_value=catalog))
    seen = []

    def handler(request):
        models = json.loads(request.content)["models"]
        seen.append(models)
        return httpx.Response(
            200,
            json={
                "model": models[0],
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            },
        )

    adapter = OpenRouterAdapter(
        model_catalog_reader=reader,
        client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(handler), **kw),
    )
    await adapter.execute({}, _args(), config, [], _callback, _callback)
    assert seen == [[other]]
    catalog["sync"]["synced"] = False
    with pytest.raises(BridgeError) as error:
        await adapter.execute({}, _args(), config, [], _callback, _callback)
    assert error.value.code == "no_free_provider"
    await adapter.execute({}, _args(model=other), config, [], _callback, _callback)
    assert seen == [[other], [other]]
    assert reader.read_provider.await_count == 2


@pytest.mark.parametrize("stage", ["prepare", "rejection", "timeout"])
async def test_attempt_evidence_is_bounded_by_actual_progress(monkeypatch, stage):
    events = []
    calls = []

    def synthetic_config(_):
        if stage == "prepare":
            raise RuntimeError("local setup failed")
        return "synthetic"

    def handler(request):
        calls.append(True)
        if stage == "timeout":
            raise httpx.ReadTimeout("synthetic")
        return httpx.Response(429)

    monkeypatch.setattr("kirabridge.agent_manager.openrouter._credential", synthetic_config)
    _mock_client(monkeypatch, handler)

    async def record(row):
        events.append(row["event"])

    with pytest.raises((RuntimeError, BridgeError, UncertainExecution)):
        await OpenRouterAdapter().execute({}, _args(), _config(), [], record, record)
    assert calls == ([] if stage == "prepare" else [True])
    assert events == ["provider_request_prepared"] + (
        [] if stage == "prepare" else ["provider_request_attempted"]
    )
