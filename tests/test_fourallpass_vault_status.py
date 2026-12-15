"""Public MCP projection for the registered desktop 4AllPass state."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import fourallpass_status as status
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


async def test_mcp_returns_only_registered_4allpass_indicator(http_bridge, monkeypatch, tmp_path):
    bridge, endpoint = http_bridge
    bridge.config.principals["local"].approval_mode = "automatic"
    selected_path = str(tmp_path / "4AllPass.app")
    registry = {"enabled": True, "apps": {"4allpass": {
        "path": selected_path, "bundle_id": status.BUNDLE_ID,
    }}}
    monkeypatch.setattr(status.family_windows, "read_registry", lambda: registry)
    monkeypatch.setattr(status.family_windows, "_installed_bundle", lambda path, bundle: (
        path == Path(selected_path) and bundle == status.BUNDLE_ID
    ))
    application = {
        "bundle_id": status.BUNDLE_ID, "app_path": selected_path, "pid": 42, "started_at": 123.0,
    }
    node = {
        "identifier": "fourallpass-vault-lock-status", "role": "AXGroup",
        "title": "", "description": "4AllPass · Gesperrt",
        "secure_value_redacted": False, "value_omitted": True,
    }
    tree = {"complete": True, "nodes": [node, {"role": "AXButton", "title": "Synthetic vault item"}]}
    read = AsyncMock(return_value={"result": {"application": application, "tree": tree}})
    monkeypatch.setattr(bridge.native_queries, "execute", read)

    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        async def current():
            return (await clients.call("local", "fourallpass_vault_status", {
                "pid": 42, "expected_started_at": 123.0,
            })).structuredContent

        assert await current() == {"vault_status": "locked"}
        assert read.await_args.args[:2] == ("local", "accessibility.inspect_metadata")
        node["description"] = "4AllPass · Vault open"
        assert await current() == {"vault_status": "unlocked"}
        tree["nodes"].append(dict(node, description="4AllPass · Locked"))
        assert await current() == {"vault_status": "unknown"}
        tree["nodes"].pop()
        tree["complete"] = False
        assert await current() == {"vault_status": "unknown"}
        tree["complete"] = True
        application["started_at"] += 1
        assert await current() == {"vault_status": "unknown"}
        application["started_at"] -= 1
        application["app_path"] = "/another/4AllPass.app"
        assert await current() == {"vault_status": "unknown"}

        read.reset_mock()
        bridge.config.principals["local"].approval_mode = "manual"
        assert (await current())["error"]["code"] == "approval_required"
        bridge.config.principals["local"].capabilities.remove("accessibility.inspect")
        assert (await current())["error"]["code"] == "forbidden"
        read.assert_not_awaited()


@pytest.mark.parametrize("role, value_omitted", [("AXButton", True), ("AXGroup", False)])
def test_vault_items_cannot_impersonate_the_status(role, value_omitted):
    node = {
        "identifier": "", "role": role, "title": "4AllPass · Locked", "description": "",
        "secure_value_redacted": False, "value_omitted": value_omitted,
    }
    assert status._observed_status({"complete": True, "nodes": [node]}) == "unknown"
