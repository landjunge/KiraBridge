"""Public MCP projection for the registered desktop 4AllPass state."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from kirabridge import fourallpass_status as status
from kirabridge.mcp_gateway.client import MCPClientPool, Peer

pytest_plugins = ("test_mcp",)


async def test_mcp_returns_only_registered_4allpass_indicator(http_bridge, monkeypatch, tmp_path):
    bridge, endpoint = http_bridge
    bridge.config.principals["local"].approval_mode = "automatic"
    selected_path = str(tmp_path / "4AllPass.app")
    registry = {
        "enabled": True,
        "apps": {
            "4allpass": {
                "path": selected_path,
                "bundle_id": status.BUNDLE_ID,
            }
        },
    }
    monkeypatch.setattr(status.family_windows, "read_registry", lambda: registry)
    monkeypatch.setattr(
        status.family_windows,
        "_installed_bundle",
        lambda path, bundle: path == Path(selected_path) and bundle == status.BUNDLE_ID,
    )
    application = {
        "bundle_id": status.BUNDLE_ID,
        "app_path": selected_path,
        "pid": 42,
        "started_at": 123.0,
    }
    node = {
        "identifier": "fourallpass-vault-lock-status",
        "role": "AXGroup",
        "title": "",
        "description": "4AllPass · Gesperrt",
        "secure_value_redacted": False,
        "value_omitted": True,
    }
    tree = {
        "complete": True,
        "nodes": [node, {"role": "AXButton", "title": "Synthetic vault item"}],
    }
    read = AsyncMock(
        return_value={
            "result": {
                "application": application,
                "tree": tree,
                "control_scope": "fourallpass",
            }
        }
    )
    monkeypatch.setattr(bridge.native_queries, "execute", read)

    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))

        async def current():
            return (
                await clients.call(
                    "local",
                    "fourallpass_vault_status",
                    {
                        "pid": 42,
                        "expected_started_at": 123.0,
                    },
                )
            ).structuredContent

        assert await current() == {"vault_status": "locked"}
        assert read.await_args.args[:2] == ("local", "accessibility.inspect_metadata")
        assert read.await_args.args[2]["control_scope"] == "fourallpass"
        read.return_value["result"].pop("control_scope")
        assert await current() == {"vault_status": "unknown"}
        read.return_value["result"]["control_scope"] = "fourallpass"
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
        "identifier": "",
        "role": role,
        "title": "4AllPass · Locked",
        "description": "",
        "secure_value_redacted": False,
        "value_omitted": value_omitted,
    }
    assert status._observed_status({"complete": True, "nodes": [node]}) == "unknown"


@pytest.mark.parametrize(
    "scenario",
    [
        "unlocked",
        "already-locked",
        "wrong-button",
        "old-helper",
        "lost-readback",
        "navigate",
        "already-there",
        "wrong-section",
    ],
)
async def test_mcp_lock_uses_one_exact_button_and_never_replays(
    http_bridge,
    monkeypatch,
    tmp_path,
    scenario,
):
    from conftest import request

    bridge, endpoint = http_bridge
    selected_path = str(tmp_path / "4AllPass.app")
    monkeypatch.setattr(status, "_registered_app", lambda: selected_path)
    application = {
        "bundle_id": status.BUNDLE_ID,
        "app_path": selected_path,
        "pid": 42,
        "started_at": 123.0,
    }
    indicator = {
        "identifier": status.STATUS_ELEMENT,
        "role": "AXGroup",
        "description": "4AllPass · Locked"
        if scenario == "already-locked"
        else "4AllPass · Vault open",
        "secure_value_redacted": False,
        "value_omitted": True,
    }
    navigation = scenario in {"navigate", "already-there", "wrong-section"}
    contract = "fourallpass_section" if navigation else "fourallpass_lock"
    region = {
        "identifier": "fourallpass-active-section",
        "role": "AXGroup",
        "description": "4AllPass · Active section · "
        + ("Settings" if scenario == "already-there" else "Vault"),
        "secure_value_redacted": False,
        "value_omitted": True,
    }
    button = {
        "identifier": "fourallpass-vault-lock-action",
        "role": "AXButton",
        "description": "4AllPass · Sign out" if scenario == "wrong-button" else "4AllPass · Lock",
        "secure_value_redacted": False,
        "value_omitted": True,
        "enabled": True,
        "actions": ["AXPress"],
        "element_token": "a" * 32,
        "revision": "b" * 64,
    }
    if navigation:
        button["identifier"] = (
            "fourallpass-section-settings"
            if scenario != "wrong-section"
            else "fourallpass-section-browser"
        )
        button["description"] = "4AllPass · Settings"
    generation = "12345678-1234-1234-1234-123456789012"
    actions = []

    async def execute(operation, arguments, **options):
        assert options["principal"] == "local"
        if operation == "accessibility.press_metadata":
            options["revalidate"]()
            assert arguments == {
                "pid": 42,
                "expected_started_at": 123.0,
                "element_token": "a" * 32,
                "control_contract": contract,
                "expected_app_path": selected_path,
                **({"expected_section": "settings"} if navigation else {}),
                "expected_revision": "b" * 64,
                "helper_pid": 84,
                "worker_generation": generation,
            }
            actions.append(operation)
            if navigation:
                region["description"] = "4AllPass · Active section · Settings"
            elif scenario != "lost-readback":
                indicator["description"] = "4AllPass · Locked"
            return {"effect": "accepted", "action_attempts": 1}
        assert operation == "accessibility.inspect_metadata"
        return {
            "application": application,
            "helper_pid": 84,
            "worker_generation": generation,
            "control_scope": "fourallpass",
            "control_contracts": [] if scenario == "old-helper" else [contract],
            "tree": {"complete": True, "nodes": [dict(indicator), dict(button), dict(region)]},
        }

    monkeypatch.setattr(bridge.system_modules, "execute", execute)
    operation = "fourallpass.section.open" if navigation else "fourallpass.vault.lock"
    lock = request(
        operation,
        {
            "pid": 42,
            "expected_started_at": 123.0,
            **({"section": "settings"} if navigation else {}),
        },
        task_id="control-vault",
    )
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        args = {"request": lock.model_dump()}
        waiting = (await clients.call("local", "task_request", args)).structuredContent
        assert waiting["state"] == "created" and waiting["approval_required"] is True
        assert actions == []
        await clients.call(
            "local", "task_submit", {**args, "approval": bridge.security.grant("local", lock)}
        )
        result = await bridge.tasks.wait("local", lock.task_id, timeout=5)
        if scenario in {"unlocked", "already-locked", "navigate", "already-there"}:
            assert result["state"] == "completed", result
            count = 1 if scenario in {"unlocked", "navigate"} else 0
            expected = {"section": "settings"} if navigation else {"vault_status": "locked"}
            assert result["result"] == {**expected, "action_attempts": count}
        elif scenario in {"wrong-button", "old-helper", "wrong-section"}:
            assert result["state"] == "failed"
            expected = (
                "fourallpass_section_unavailable" if navigation else "fourallpass_lock_unavailable"
            )
            assert result["error"]["code"] == expected
            count = 0
        else:
            assert result["state"] == "unknown"
            assert result["error"]["code"] == "fourallpass_lock_unknown"
            count = 1
        await clients.call("local", "task_request", args)
        assert actions == ["accessibility.press_metadata"] * count


@pytest.mark.parametrize(
    "layer,generation,ready_after,in_scope,expected",
    [
        (0, "123.000000", 1, True, "completed"),
        (0, "123.000000", 3, True, "completed"),
        (0, "123.000000", 6, True, "completed"),
        (25, "123.000000", 1, True, "unknown"),
        (0, "122.000000", 1, True, "unknown"),
        (0, "123.000000", 1, False, "failed"),
    ],
)
async def test_mcp_show_verifies_window_for_exact_launch(
    http_bridge,
    monkeypatch,
    layer,
    generation,
    ready_after,
    in_scope,
    expected,
):
    from conftest import request

    bridge, endpoint = http_bridge
    root = Path(bridge.config.principals["local"].roots[0])
    bundle = (root if in_scope else root.parent) / "4AllPass.app"
    bundle.mkdir()
    path = str(bundle.resolve())
    monkeypatch.setattr(status, "_registered_app", lambda: path)
    monkeypatch.setattr(status, "_WINDOW_READ_DELAYS", (0,) * 6)
    calls = []

    async def execute(operation, arguments, **options):
        calls.append(operation)
        if operation == "apps.launch":
            assert bridge.desktop_input.lock.locked()
            options["revalidate"]()
            assert arguments == {"app_path": path}
            return {
                "effect": "accepted",
                "application": {
                    "bundle_id": status.BUNDLE_ID,
                    "app_path": path,
                    "pid": 42,
                    "started_at": 123.0,
                },
            }
        assert operation == "windows.list"
        assert not bridge.desktop_input.lock.locked()
        assert arguments == {
            "owner_pid": 42,
            "expected_start": "123.000000",
            "include_titles": False,
        }
        if calls.count("windows.list") < ready_after:
            return {"windows": []}
        return {
            "windows": [
                {
                    "owner_pid": 42,
                    "application_start": generation,
                    "layer": layer,
                    "on_screen": True,
                }
            ]
        }

    monkeypatch.setattr(bridge.system_modules, "execute", execute)
    show = request("fourallpass.show", {}, task_id="show-vault")
    args = {"request": show.model_dump()}
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))
        waiting = (await clients.call("local", "task_request", args)).structuredContent
        assert waiting["state"] == "created" and waiting["approval_required"] is True
        assert calls == []
        await clients.call(
            "local", "task_submit", {**args, "approval": bridge.security.grant("local", show)}
        )
        result = await bridge.tasks.wait("local", show.task_id, timeout=5)
        assert result["state"] == expected, result.get("error")
        if expected == "completed":
            assert result["result"] == {"window_status": "visible", "action_attempts": 1}
        elif expected == "unknown":
            assert result["error"]["code"] == "fourallpass_show_unknown"
        else:
            assert result["error"]["code"] == "path_denied"
        await clients.call("local", "task_request", args)
        reads = ready_after if expected == "completed" else 6
        assert calls == (["apps.launch"] + ["windows.list"] * reads if in_scope else [])
