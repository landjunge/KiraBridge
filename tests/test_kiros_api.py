"""KirOS view of the kirabridge.kiros_api facade: stability contract, no secrets."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import httpx
import pytest

from kirabridge import kiros_api
from kirabridge.bridge_core.models import BridgeError

EXPECTED_NAMES = {
    "ACPClient",
    "CompletionInput",
    "KIROS_WORKER_PROTOCOL",
    "MCPClientPool",
    "OPENROUTER_DEFAULT_MODEL",
    "OPENROUTER_DEEPSEEK_MAX_PRICE",
    "OPENROUTER_FREE_MODELS",
    "OPENROUTER_MEMORY_CREDENTIAL_SOURCE",
    "OPENROUTER_PAID_MODELS",
    "OPENROUTER_TOOL_MODELS",
    "OpenRouterAdapter",
    "credential_status",
    "keychain_credential",
    "keychain_status",
    "load_bridge_config",
    "local_peer",
    "opencode_credential",
    "record_completion",
}

_SECRET_SHAPE = re.compile(r"sk-[A-Za-z0-9_-]{8,}|[A-Za-z0-9_-]{32,}")


def test_all_names_importable_from_caller_view():
    for name in EXPECTED_NAMES:
        assert hasattr(kiros_api, name), f"{name} is missing from the facade"


def test_all_matches_stability_contract():
    assert set(kiros_api.__all__) == EXPECTED_NAMES
    assert sorted(kiros_api.__all__) == list(kiros_api.__all__)


def test_exported_types_unchanged():
    assert isinstance(kiros_api.OPENROUTER_FREE_MODELS, frozenset)
    assert isinstance(kiros_api.OPENROUTER_PAID_MODELS, frozenset)
    assert isinstance(kiros_api.OPENROUTER_DEEPSEEK_MAX_PRICE, dict)
    assert isinstance(kiros_api.OPENROUTER_DEFAULT_MODEL, str)
    assert kiros_api.OPENROUTER_DEFAULT_MODEL in kiros_api.OPENROUTER_FREE_MODELS
    assert not (kiros_api.OPENROUTER_FREE_MODELS & kiros_api.OPENROUTER_PAID_MODELS)


def test_facade_reexports_are_canonical_objects():
    from kirabridge import openrouter_models
    from kirabridge.agent_manager import acp, openrouter, openrouter_credentials
    from kirabridge.completion_handoff import record_completion as canonical_record

    assert kiros_api.OpenRouterAdapter is openrouter.OpenRouterAdapter
    assert kiros_api.ACPClient is acp.ACPClient
    assert kiros_api.keychain_credential is openrouter_credentials.keychain_credential
    assert kiros_api.credential_status is openrouter_credentials.credential_status
    assert kiros_api.keychain_status is openrouter_credentials.keychain_status
    assert kiros_api.opencode_credential is openrouter_credentials.opencode_credential
    assert kiros_api.record_completion is canonical_record
    from kirabridge import completion_handoff, local_runtime
    from kirabridge.agent_manager import kiros
    from kirabridge.bridge_core import config
    from kirabridge.mcp_gateway import client

    assert kiros_api.CompletionInput is completion_handoff.CompletionInput
    assert kiros_api.MCPClientPool is client.MCPClientPool
    assert kiros_api.load_bridge_config is config.load_config
    assert kiros_api.local_peer is local_runtime.peer
    assert kiros_api.KIROS_WORKER_PROTOCOL == kiros.KIROS_WORKER_PROTOCOL == "1"
    assert kiros_api.OPENROUTER_FREE_MODELS is openrouter_models.OPENROUTER_FREE_MODELS
    assert kiros_api.OPENROUTER_PAID_MODELS is openrouter_models.OPENROUTER_PAID_MODELS
    assert kiros_api.OPENROUTER_TOOL_MODELS is openrouter_models.OPENROUTER_TOOL_MODELS
    assert kiros_api.OPENROUTER_DEFAULT_MODEL == openrouter_models.OPENROUTER_DEFAULT_MODEL
    assert kiros_api.OPENROUTER_DEEPSEEK_MAX_PRICE == (
        openrouter_models.OPENROUTER_DEEPSEEK_MAX_PRICE
    )


def test_no_export_is_a_secret_string():
    for name in kiros_api.__all__:
        value = getattr(kiros_api, name)
        if isinstance(value, str):
            assert not _SECRET_SHAPE.fullmatch(value), f"{name} looks like a secret"
        elif isinstance(value, (frozenset, set)):
            assert all(not _SECRET_SHAPE.fullmatch(item) for item in value)
        elif isinstance(value, dict):
            assert all(not _SECRET_SHAPE.fullmatch(str(item)) for item in value)


def test_facade_exports_are_callable_or_data():
    for name in kiros_api.__all__:
        value = getattr(kiros_api, name)
        assert callable(value) or isinstance(value, (str, dict, frozenset)), (
            f"{name} has an unexpected export kind {type(value)!r}"
        )


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_name_importable_via_from_import(name):
    assert getattr(__import__("kirabridge.kiros_api", fromlist=[name]), name) is not None


class _Host:
    def __init__(self, names=("read_file",)):
        self.names = names
        self.calls = []

    async def list_tools(self):
        return [
            SimpleNamespace(
                name=name,
                description="synthetic",
                inputSchema={"type": "object", "properties": {"path": {"type": "string"}}},
            )
            for name in self.names
        ]

    async def call(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(isError=False, structuredContent={"ok": True}, content=[])


def _tool_config(**overrides):
    values = dict(
        model=kiros_api.OPENROUTER_DEFAULT_MODEL,
        openrouter_fallback_models=[],
        openrouter_max_prompt_bytes=65536,
        openrouter_max_output_tokens=256,
        openrouter_max_turns=4,
        openrouter_max_tool_calls=4,
        openrouter_max_tool_result_bytes=4096,
        openrouter_allow_paid=False,
        openrouter_credential_source="environment",
        api_key_env="OPENROUTER_API_KEY",
        openrouter_mcp_tools=["read_file"],
        openrouter_mcp_operations=[],
        openrouter_mcp_read_roots=[],
    )
    values.update(overrides)
    return SimpleNamespace(**values)


def _tool_args(**overrides):
    values = dict(
        agent="kiros",
        prompt="read it",
        timeout=15,
        cwd="/tmp",
        mcp_grants=[],
        mcp_operations=[],
        mcp_read_roots=[],
    )
    values.update(overrides)
    return SimpleNamespace(**values)


async def _noop(_event):
    return None


def _client(handler):
    def factory(**kwargs):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), **kwargs)

    return factory


async def test_in_process_tool_host_reuses_bounded_tool_loop(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-host-key")
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "read_file", "arguments": '{"path":"a.txt"}'},
                    }
                ],
            }
            finish = "tool_calls"
        else:
            message, finish = {"role": "assistant", "content": "done"}, "stop"
        return httpx.Response(
            200,
            json={
                "id": "req",
                "model": kiros_api.OPENROUTER_DEFAULT_MODEL,
                "choices": [{"message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0},
            },
        )

    host = _Host()
    adapter = kiros_api.OpenRouterAdapter(client_factory=_client(handler), tool_host=host)
    result = await adapter.execute({}, _tool_args(), _tool_config(), [], _noop, _noop)
    assert result["success"] and result["text"] == "done"
    assert host.calls == [("read_file", {"path": "a.txt"})]
    assert bodies[0]["tools"][0]["function"]["name"] == "read_file"
    assert bodies[1]["messages"][-1] == {
        "role": "tool",
        "tool_call_id": "call_1",
        "content": '{"ok":true}',
    }
    assert result["evidence"]["tool_call_count"] == 1


@pytest.mark.parametrize(
    ("host", "config", "args", "code"),
    [
        (_Host(("unlisted",)), {}, {}, "agent_tools_denied"),
        (
            _Host(tuple(f"t{i}" for i in range(17))),
            {"openrouter_mcp_tools": [f"t{i}" for i in range(17)]},
            {},
            "agent_tools_denied",
        ),
        (_Host(), {"openrouter_mcp_tools": []}, {}, "agent_tools_denied"),
        (_Host(), {"model": "nvidia/nemotron-3-ultra-550b-a55b:free"}, {}, "agent_tools_denied"),
        (
            _Host(),
            {"openrouter_fallback_models": ["nvidia/nemotron-3-ultra-550b-a55b:free"]},
            {},
            "agent_config",
        ),
        (_Host(), {}, {"mcp_operations": ["file.read"]}, "agent_config"),
    ],
)
async def test_in_process_tool_host_keeps_catalog_and_model_gates(
    monkeypatch, host, config, args, code
):
    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-host-key")

    def handler(_request):
        raise AssertionError("no tool call may be dispatched")

    adapter = kiros_api.OpenRouterAdapter(client_factory=_client(handler), tool_host=host)
    with pytest.raises(BridgeError) as exc:
        await adapter.execute({}, _tool_args(**args), _tool_config(**config), [], _noop, _noop)
    assert exc.value.code == code
    assert host.calls == []


def test_memory_credential_source_reads_caller_provider_only(monkeypatch):
    from kirabridge.agent_manager import openrouter

    monkeypatch.setenv("OPENROUTER_API_KEY", "synthetic-env-must-not-win")
    config = SimpleNamespace(
        openrouter_credential_source=kiros_api.OPENROUTER_MEMORY_CREDENTIAL_SOURCE,
        openrouter_credential_provider=lambda: "synthetic-memory-key",
        api_key_env="OPENROUTER_API_KEY",
    )
    assert openrouter._credential(config) == "synthetic-memory-key"


@pytest.mark.parametrize("provider", [None, "synthetic-plain-value", lambda: "", lambda: None])
def test_memory_credential_source_fails_closed_without_callable_key(provider):
    from kirabridge.agent_manager import openrouter

    config = SimpleNamespace(
        openrouter_credential_source="memory", openrouter_credential_provider=provider
    )
    with pytest.raises(BridgeError) as exc:
        openrouter._credential(config)
    assert exc.value.code == "agent_auth"
    assert "synthetic-plain-value" not in str(exc.value)


def test_opencode_credential_is_public_alias_of_private_reader(monkeypatch):
    from kirabridge.agent_manager import openrouter_credentials

    monkeypatch.setattr(openrouter_credentials, "_opencode_credential", lambda: None)
    assert kiros_api.opencode_credential() is None
