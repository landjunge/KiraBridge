import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.agent_manager.tollgate_catalog import (
    TOOL_NAME,
    TollGateModelCatalogReader,
    _project_catalog,
)
from kirabridge.discovery import _apply_tollgate_model_catalog


def _payload():
    return {
        "schema": "kirabridge.tollgate-model-catalog.v1",
        "source": "tollgate",
        "status": "available",
        "contract": "tollgate.kiros.v1",
        "need": ["text"],
        "matches": [
            {
                "provider": "openrouter",
                "model": "particle-ai/particle-1:free",
                "capabilities": ["text", "tools"],
                "context_tokens": 128000,
                "max_output_tokens": 8192,
                "lifecycle": "active",
                "retire_on": None,
                "successor": None,
                "data_status": "official",
                "prices": [
                    {
                        "component": "input",
                        "amount": "0",
                        "currency": "USD",
                        "unit": "1M_tokens",
                        "status": "official",
                    },
                    {
                        "component": "output",
                        "amount": "0",
                        "currency": "USD",
                        "unit": "1M_tokens",
                        "status": "official",
                    },
                ],
            }
        ],
        "unknown_capabilities": [],
        "catalog_revision": {"epoch": "test-epoch", "revision": 7},
        "sync": {
            "synced": True,
            "stale_warning": False,
            "age_s": 10,
            "last_ok_at": "2026-12-06T00:00:00+00:00",
        },
    }


class FakePool:
    instances = []
    payload = _payload()
    tools = [SimpleNamespace(name=TOOL_NAME)]

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.peers = []
        self.calls = []
        self.__class__.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def connect(self, peer):
        self.peers.append(peer)

    async def list_tools(self, peer_id):
        assert peer_id == "tollgate-model-catalog"
        return self.tools

    async def call(self, peer_id, name, arguments):
        assert peer_id == "tollgate-model-catalog"
        assert name == TOOL_NAME
        self.calls.append(arguments)
        return SimpleNamespace(
            isError=False,
            structuredContent=None,
            content=[SimpleNamespace(text='{"ok":true,"result":' + json.dumps(self.payload) + "}")],
        )


@pytest.fixture
def reader(monkeypatch, tmp_path):
    FakePool.instances = []
    FakePool.tools = [SimpleNamespace(name=TOOL_NAME)]
    FakePool.payload = _payload()
    package = SimpleNamespace(
        __file__=str(tmp_path / "site-packages" / "tollgate" / "__init__.py"),
        data_home=lambda: tmp_path / "tollgate-data",
    )
    safe_mcp = SimpleNamespace(
        __file__=str(tmp_path / "site-packages" / "tollgate" / "mcp.py"),
        CATALOG_ONLY_MODE_VERSION=1,
    )
    monkeypatch.setattr(
        "kirabridge.agent_manager.tollgate_catalog.importlib.import_module",
        lambda name: safe_mcp,
    )
    settings = SimpleNamespace(
        source_commit="0" * 40,
        source_package_sha256="a" * 64,
    )
    return TollGateModelCatalogReader(
        settings,
        pool_factory=FakePool,
        loader=lambda _settings: package,
    )


@pytest.mark.asyncio
async def test_catalog_reader_uses_catalog_only_mcp_and_caches_confirmed_pages(reader):
    first = await reader.read_openrouter(["particle-ai/particle-1:free"])
    second = await reader.read_openrouter(["particle-ai/particle-1:free"])

    assert first["status"] == "available"
    assert first["source"] == "tollgate"
    assert first["catalog_revision"] == {"epoch": "test-epoch", "revision": 7}
    assert first["models"][0]["model"] == "particle-ai/particle-1:free"
    assert first["missing_model_ids"] == []
    assert first["cached"] is False
    assert second["cached"] is True
    assert len(FakePool.instances) == 1
    peer = FakePool.instances[0].peers[0]
    assert peer.args == ("-m", "tollgate", "--catalog-only")
    assert set(peer.env) == {"HOME", "PATH", "PYTHONNOUSERSITE", "TOLLGATE_HOME"}
    assert FakePool.instances[0].calls[0]["model_ids"] == ["particle-ai/particle-1:free"]


@pytest.mark.asyncio
async def test_catalog_reader_reports_missing_and_unknown_candidates_separately(reader):
    FakePool.payload["unknown_capabilities"] = [
        {"provider": "openrouter", "model": "unknown/model", "capabilities": None}
    ]
    FakePool.payload["matches"] = [
        *FakePool.payload["matches"],
        {
            "provider": "openrouter",
            "model": "unknown/model",
            "capabilities": None,
        },
    ]
    result = await reader.read_openrouter(
        ["particle-ai/particle-1:free", "unknown/model", "missing/model"]
    )
    assert result["unknown_model_ids"] == ["unknown/model"]
    assert result["missing_model_ids"] == ["missing/model"]
    assert [item["model"] for item in result["models"]] == ["particle-ai/particle-1:free"]


@pytest.mark.asyncio
async def test_catalog_reader_fails_closed_when_pinned_package_lacks_safe_mode(reader, monkeypatch):
    from kirabridge.agent_manager import tollgate_catalog

    monkeypatch.setattr(
        tollgate_catalog.importlib,
        "import_module",
        lambda _name: SimpleNamespace(
            __file__=str(Path(reader.loader(reader.settings).__file__).parent / "mcp.py"),
            CATALOG_ONLY_MODE_VERSION=0,
        ),
    )
    result = await reader.read_openrouter(["particle-ai/particle-1:free"])
    assert result["status"] == "unavailable"
    assert result["reason"] == "catalog_safe_mode_unavailable"
    assert not FakePool.instances


def test_inventory_selection_intersects_tollgate_catalog_and_local_route_policy():
    agent = {
        "selectable_models": [
            {"id": "particle-ai/particle-1:free", "paid": False, "tools": True},
            {"id": "not-in-catalog", "paid": False, "tools": True},
        ]
    }
    catalog = _project_catalog(
        _payload(),
        ["particle-ai/particle-1:free", "not-in-catalog"],
    )
    _apply_tollgate_model_catalog(agent, catalog)
    assert [item["id"] for item in agent["selectable_models"]] == ["particle-ai/particle-1:free"]
    selected = agent["selectable_models"][0]
    assert selected["provider"] == "openrouter"
    assert selected["context_tokens"] == 128000
    assert selected["tools"] is True
    assert {price["component"] for price in selected["prices"]} == {"input", "output"}
    assert agent["model_catalog"]["selection_source"] == (
        "tollgate_catalog_intersected_with_local_route_policy"
    )


def test_inventory_does_not_replace_local_candidates_when_tollgate_is_unavailable():
    agent = {"selectable_models": [{"id": "local-choice", "paid": False, "tools": False}]}
    _apply_tollgate_model_catalog(agent, {"status": "unavailable", "reason": "offline"})
    assert agent["selectable_models"] == [{"id": "local-choice", "paid": False, "tools": False}]
    assert agent["model_catalog"]["selection_source"] == "local_route_policy_fallback"


@pytest.mark.asyncio
async def test_agent_inventory_projects_tollgate_candidates_per_openrouter_profile(
    bridge, config, monkeypatch
):
    from kirabridge import discovery
    from kirabridge.bridge_core.config import AgentConfig

    config.principals["local"].agents = ["openrouter", "worker_openrouter"]
    config.agents["openrouter"] = AgentConfig(
        kind="openrouter_api",
        model="particle-ai/particle-1:free",
    )
    worker_model = "baidu/ernie-5.5-flash-preview:free"
    config.agents["worker_openrouter"] = AgentConfig(
        kind="openrouter_api",
        model=worker_model,
    )
    primary_catalog = _project_catalog(_payload(), ["particle-ai/particle-1:free", worker_model])
    worker_payload = _payload()
    worker_payload["matches"][0]["model"] = worker_model
    worker_payload["catalog_revision"]["revision"] = 8
    worker_catalog = _project_catalog(worker_payload, [worker_model])
    catalog_reader = AsyncMock(
        side_effect=lambda profile: (
            worker_catalog if profile.model == worker_model else primary_catalog
        )
    )
    monkeypatch.setattr(
        bridge.agents,
        "openrouter_model_catalog",
        catalog_reader,
    )
    monkeypatch.setattr(
        discovery,
        "live",
        AsyncMock(
            return_value={
                "terminal_observation": {
                    "status": "available",
                    "sessions": [],
                    "transport_observations": {},
                    "catalog_status": "complete",
                }
            }
        ),
    )
    monkeypatch.setattr(
        "kirabridge.agent_manager.cli_versions.inventory",
        AsyncMock(return_value=[]),
    )
    monkeypatch.setattr(discovery, "_record_cli_versions", lambda *_: None)

    result = await discovery.inventory(bridge, "local")
    agent = next(item for item in result["agents"] if item["id"] == "openrouter")
    worker = next(item for item in result["agents"] if item["id"] == "worker_openrouter")
    assert [item["id"] for item in agent["selectable_models"]] == ["particle-ai/particle-1:free"]
    assert [item["id"] for item in worker["selectable_models"]] == [worker_model]
    assert agent["model_catalog"]["catalog_revision"] == {
        "epoch": "test-epoch",
        "revision": 7,
    }
    assert worker["model_catalog"]["catalog_revision"] == {
        "epoch": "test-epoch",
        "revision": 8,
    }
    assert {call.args[0].model for call in catalog_reader.await_args_list} == {
        "particle-ai/particle-1:free",
        worker_model,
    }
