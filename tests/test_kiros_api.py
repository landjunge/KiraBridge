"""KirOS view of the kirabridge.kiros_api facade: the daemon MCP path only."""

from __future__ import annotations

import pytest

from kirabridge import kiros_api

EXPECTED_NAMES = {
    "MCPClientPool",
    "claim_team_turn",
    "codex_verified_answer",
    "load_bridge_config",
    "local_peer",
    "team_role_profiles",
}


def test_all_matches_stability_contract():
    assert set(kiros_api.__all__) == EXPECTED_NAMES
    assert sorted(kiros_api.__all__) == list(kiros_api.__all__)


def test_facade_reexports_are_canonical_objects():
    from kirabridge import local_runtime
    from kirabridge.bridge_core import config
    from kirabridge.mcp_gateway import client

    assert kiros_api.MCPClientPool is client.MCPClientPool
    assert kiros_api.load_bridge_config is config.load_config
    assert kiros_api.local_peer is local_runtime.peer
    from kirabridge.platform_adapters import codex_host

    assert kiros_api.codex_verified_answer is codex_host._verified_answer


def test_no_provider_credential_or_agent_exports():
    for gone in (
        "OpenRouterAdapter",
        "keychain_credential",
        "opencode_credential",
        "OPENROUTER_MEMORY_CREDENTIAL_SOURCE",
        "OPENROUTER_FREE_MODELS",
        "ACPClient",
    ):
        assert not hasattr(kiros_api, gone)


@pytest.mark.parametrize("name", sorted(EXPECTED_NAMES))
def test_name_importable_via_from_import(name):
    assert callable(getattr(__import__("kirabridge.kiros_api", fromlist=[name]), name))
