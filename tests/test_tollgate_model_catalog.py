import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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
async def test_agent_inventory_projects_tollgate_candidates_for_the_kiros_team_editor(
    bridge, config, monkeypatch
):
    from kirabridge import discovery
    from kirabridge.bridge_core.config import AgentConfig

    config.principals["local"].agents = ["openrouter"]
    config.agents["openrouter"] = AgentConfig(
        kind="openrouter_api",
        model="particle-ai/particle-1:free",
    )
    catalog = _project_catalog(
        _payload(),
        [
            "particle-ai/particle-1:free",
            "baidu/ernie-5.5-flash-preview:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
        ],
    )
    monkeypatch.setattr(
        bridge.agents,
        "openrouter_model_catalog",
        AsyncMock(return_value=catalog),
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
    assert [item["id"] for item in agent["selectable_models"]] == ["particle-ai/particle-1:free"]
    assert agent["model_catalog"]["catalog_revision"] == {
        "epoch": "test-epoch",
        "revision": 7,
    }


def test_project_catalog_is_provider_scoped_for_groq():
    payload = _payload()
    payload["matches"][0]["provider"] = "groq"
    payload["matches"][0]["model"] = "llama-x"
    assert _project_catalog(payload, ["llama-x"], "groq")["models"][0]["model"] == "llama-x"
    assert _project_catalog(payload, ["llama-x"], "openrouter")["models"] == []
    assert _project_catalog(payload, ["llama-x"], "groq")["provider"] == "groq"


def test_reader_without_settings_reports_unconfigured():
    import asyncio

    result = asyncio.run(TollGateModelCatalogReader(None).read_provider("groq", ["m"]))
    assert result["status"] == "unavailable" and result["reason"] == "tollgate_unconfigured"


async def test_scoped_preview_without_dispatch(bridge, config, monkeypatch):
    from kirabridge.bridge_core.config import AgentConfig
    from kirabridge.model_router.preview import preview

    config.principals["local"].agents = ["openrouter"]
    config.agents["openrouter"] = AgentConfig(kind="openrouter_api")
    config.agents["openrouter"].openrouter_auto_free = True
    catalog = _project_catalog(_payload(), ["particle-ai/particle-1:free"])
    read = AsyncMock(return_value=catalog)
    monkeypatch.setattr(bridge.agents.tollgate_model_catalog, "read_page", read)
    view = await preview(bridge, "local", "openrouter")
    read.assert_awaited_once_with("openrouter", 0)
    assert view["free_candidates"][0]["model"] == "particle-ai/particle-1:free"
    assert view["catalog"]["models"][0]["local_agents"] == ["openrouter"]
    assert view["execution_started"] is False
    assert view["task_authorization"] == "not_requested"
    assert view["credential_status"] == "unverified"
    catalog["status"] = "stale"
    assert not (await preview(bridge, "local", "openrouter"))["free_candidates"]
    catalog["status"] = "available"
    config.principals["local"].agents = []
    assert not (await preview(bridge, "local", "openrouter"))["free_candidates"]


def test_page_without_settings_reports_unconfigured():
    import asyncio

    result = asyncio.run(TollGateModelCatalogReader(None).read_page("groq"))
    assert result["status"] == "unavailable" and result["reason"] == "tollgate_unconfigured"


async def test_preview_fixed_or_unapproved(bridge, config, monkeypatch):
    from kirabridge.bridge_core.config import AgentConfig
    from kirabridge.model_router.preview import preview

    config.principals["local"].agents = ["openrouter"]
    config.agents["openrouter"] = AgentConfig(kind="openrouter_api")
    key = _payload()["matches"][0]["model"]
    reader = bridge.agents.tollgate_model_catalog
    catalog = _project_catalog(_payload(), [key])
    monkeypatch.setattr(reader, "read_page", AsyncMock(return_value=catalog))
    monkeypatch.setattr(reader, "read_provider", AsyncMock(return_value=catalog))
    view = await preview(bridge, "local", "openrouter")
    assert not view["free_candidates"]
    assert view["catalog"]["models"][0]["free_route_exclusion"] == "auto_route_not_approved"
    exact = await preview(bridge, "local", "openrouter", model=key)
    reader.read_provider.assert_awaited_once_with("openrouter", [key])
    assert exact["pinned"] == {"provider": "openrouter", "model": key}
    assert exact["mode"] == "fixed" and not exact["free_candidates"]


def test_unknown_capabilities_keep_rates_without_entering_matches():
    payload = _payload()
    item = payload["matches"].pop()
    item["capabilities"] = None
    payload["unknown_capabilities"] = [item]
    view = _project_catalog(payload, [item["model"]])
    assert not view["models"]
    assert view["unknown_capability_prices"][item["model"]][0]["amount"] == "0"


def test_invalid_additional_rate_cannot_disappear():
    payload = _payload()
    payload["matches"][0]["prices"].append({"component": "input", "amount": 1})
    with pytest.raises(ValueError, match="Invalid catalogue price"):
        _project_catalog(payload, ["particle-ai/particle-1:free"])


@pytest.mark.parametrize(
    "case", ["allowed", "unbound", "revoked", "stale", "offline", "paid", "unsynced", "warning"]
)
async def test_worker_inventory_requires_current_scope_and_matching_price(case):
    from kirabridge.discovery import _scoped_openrouter_inventory

    payload = _payload()
    key = payload["matches"][0]["model"]
    if case == "paid":
        payload["matches"][0]["prices"][0]["amount"] = "1"
    catalog = _project_catalog(payload, [key])
    if case == "unsynced":
        catalog["sync"]["synced"] = False
    if case == "warning":
        catalog["sync"]["stale_warning"] = True
    if case in {"stale", "offline"}:
        catalog["status"] = "stale" if case == "stale" else "unavailable"
    read = AsyncMock(return_value=catalog)
    scope = Mock(side_effect=[{key}, set() if case == "revoked" else {key}])
    bridge = SimpleNamespace(
        kiros_openrouter_authority=None
        if case == "unbound"
        else SimpleNamespace(selectable_models=scope),
        agents=SimpleNamespace(tollgate_model_catalog=SimpleNamespace(read_openrouter=read)),
    )
    agent = {
        "id": "worker",
        "configured_model": key,
        "selectable_models": [
            {"id": key, "paid": False, "tools": False},
            {"id": "outside", "paid": False, "tools": True},
        ],
    }

    await _scoped_openrouter_inventory(bridge, agent, "session")
    if case == "unbound":
        read.assert_not_awaited()
    else:
        read.assert_awaited_once_with([key])
        assert scope.call_count == 2
        scope.assert_called_with("session", "worker")
    if case == "allowed":
        assert [m["id"] for m in agent["selectable_models"]] == [key]
        assert agent["selectable_models"][0]["tools"] is False
        assert agent["configured_model"] == key
    else:
        assert agent["selectable_models"] == []
        assert agent["configured_model"] is None
