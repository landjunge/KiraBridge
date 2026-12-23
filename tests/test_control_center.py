import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from conftest import request

from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
from kirabridge.bridge_core.config import (
    AgentConfig,
    Config,
    PrincipalConfig,
    TeamWorkerConfig,
    load_config,
)
from kirabridge.bridge_core.models import BridgeError, State
from kirabridge.control_center import configure_access, replace_section
from kirabridge.message_manager import MessageSend
from kirabridge.operator_application import operator_application
from kirabridge.permissions import LEVELS, automatic_for, level_for

KEY = "control-center-test-" + "x" * 48


def headers():
    return {"Authorization": "Bearer " + signed_token(KEY, "session"), "Origin": ORIGIN}


def test_three_levels_preserve_legacy_and_enforce_selected_approvals():
    assert list(LEVELS.values()) == ["Voll erlaubt", "Mittel", "Nur mit Erlaubnis"]
    legacy = PrincipalConfig(approval_mode="automatic")
    assert automatic_for(legacy, "file.write")
    medium = legacy.model_copy(update={"permission_level": "medium"})
    assert automatic_for(medium, "file.read")
    assert not automatic_for(medium, "file.write")
    assert not automatic_for(medium, "terminal.execute")
    assert not automatic_for(medium, "agent.execute")
    full = medium.model_copy(update={"permission_level": "full"})
    assert automatic_for(full, "terminal.execute")
    ask = full.model_copy(update={"permission_level": "ask"})
    assert not automatic_for(ask, "file.read")
    assert level_for(ask) == "ask"


def test_chatgpt_terminal_standing_grant_survives_reconfiguration_and_reload(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[principals.chatgpt]\npermission_level="full"\nautomatic_operations=["session.input"]\n'
        "[session_input_policy]\nenabled=false\nprincipals=[]\n"
        "[voice_messaging]\ntimeout_seconds=60\n"
    )
    configure_access(path, level="full")
    config = load_config(str(path))
    assert config.principals["chatgpt"].automatic_operations == ["session.input"]
    assert {"session.inspect", "session.input", "terminal.execute"} <= set(
        config.principals["chatgpt"].capabilities
    )
    configure_access(path)
    reloaded = load_config(str(path))
    assert reloaded.principals["chatgpt"].automatic_operations == ["session.input"]
    assert not reloaded.session_input_policy.enabled
    assert reloaded.voice_messaging.timeout_seconds == 60


@pytest.mark.asyncio
async def test_medium_write_waits_for_approval_then_executes_once(bridge, config):
    policy = config.principals["local"]
    policy.approval_mode = "automatic"
    policy.permission_level = "medium"
    path = __import__("pathlib").Path(policy.roots[0]) / "medium.txt"
    task = request("file.write", {"path": str(path), "text": "approved once"})
    async with bridge:
        queued = bridge.prepare("local", task)
        assert queued["state"] == "created" and not path.exists()
        bridge.tasks.approve(task.task_id)
        final = await bridge.tasks.wait("local", task.task_id, timeout=3)
        assert final["state"] == "completed" and path.read_text() == "approved once"
        assert bridge.prepare("local", task)["state"] == "completed"


def test_full_access_persists_all_grants_and_mutual_peers(tmp_path):
    path = tmp_path / "config.toml"
    credentials = tmp_path / "credentials.json"
    credentials.write_text('{"local":"never-rotate-this-credential"}')
    original = credentials.read_bytes()
    config = Config(
        data_dir=str(tmp_path / "state"),
        credentials_file=str(credentials),
        principals={
            name: PrincipalConfig(roots=[str(tmp_path)])
            for name in ["local", "chatgpt", "grok_app", "codex", "grok"]
        },
        agents={"codex": AgentConfig(kind="codex", executable="/bin/echo")},
    )
    source = (
        "data_dir = "
        + json.dumps(config.data_dir)
        + "\ncredentials_file = "
        + json.dumps(str(credentials))
        + "\n"
    )
    for name, p in config.principals.items():
        source = replace_section(source, "principals." + name, p.model_dump())
    for name, p in config.agents.items():
        source = replace_section(source, "agents." + name, p.model_dump())
    path.write_text(source)
    updated = configure_access(path, level="full")
    assert credentials.read_bytes() == original
    for name, policy in updated.principals.items():
        assert policy.permission_level == "full" and policy.allow_any_executable
        assert policy.roots == policy.read_roots == policy.terminal_roots == ["/"]
        assert set(policy.message_peers) == set(updated.principals) - {name}
        assert {"session.open", "session.input", "agent.execute"} <= set(policy.capabilities)
    assert updated.agents["codex"].sandbox_mode == "danger-full-access"
    assert updated.agents["codex"].bridge_tools
    changed = configure_access(path, level="medium")
    assert changed.principals["grok_app"].roots == ["/"]
    assert not automatic_for(changed.principals["grok_app"], "terminal.execute")
    assert load_config(str(path)).principals["grok_app"].permission_level == "medium"


@pytest.mark.asyncio
async def test_control_requires_login_and_local_origin(bridge):
    app = ApprovalConsole(operator_application(bridge), KEY)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.get("/api/control/status")).status_code == 401
        result = await client.post(
            "/api/control/action",
            headers={**headers(), "Origin": "https://foreign.example"},
            json={},
        )
        assert result.status_code == 403
        assert (await client.get("/")).status_code == 200
        assert "center.js" in (await client.get("/")).text
        assert "family-workspace" in (await client.get("/")).text
        family_css = await client.get("/family-console.css")
        assert family_css.status_code == 200
        expected_columns = "var(--side-panel-width) minmax(0, 1fr) var(--side-panel-width)"
        assert expected_columns in family_css.text
        assert (await client.get("/protocol")).status_code == 200
        assert (await client.get("/api/cli")).status_code == 401


@pytest.mark.asyncio
async def test_header_shares_only_inflight_health_reads(bridge, monkeypatch):
    control = operator_application(bridge).control
    started = asyncio.Event()
    release = asyncio.Event()

    async def health(*args, **kwargs):
        started.set()
        await release.wait()
        return {"dispatcher_active": True}

    rpc = AsyncMock(side_effect=health)
    monkeypatch.setattr(control, "rpc", rpc)
    async with asyncio.timeout(3):
        first = asyncio.create_task(control.header_status())
        await started.wait()
        second = asyncio.create_task(control.header_status())
        await asyncio.sleep(0)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        assert (await second)["bridge"] == {"dispatcher_active": True}
        assert rpc.await_count == 1
        await control.header_status()
        assert rpc.await_count == 2


@pytest.mark.asyncio
async def test_native_header_observes_recovery_without_process_inventory(bridge, monkeypatch):
    app = ApprovalConsole(operator_application(bridge), KEY)
    control = app.control_center.service
    rpc = AsyncMock(
        side_effect=[
            BridgeError("unreachable", "private detail"),
            {"dispatcher_active": True, "runtime": {"pid": 99}},
            {"dispatcher_active": False},
            {},
        ]
    )
    monkeypatch.setattr(control, "rpc", rpc)
    monkeypatch.setattr(
        control, "maintenance", Mock(side_effect=[None, None, {"id": "secret"}, None])
    )
    monkeypatch.setattr(control, "processes", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(control, "command", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(control, "busy", lambda: {"tasks": 1, "message_jobs": 0, "team_work": 0})
    assert control.queries.pending_count() == 0
    path = bridge.config.principals["local"].roots[0]
    for i in range(25):
        task = request(arguments={"path": path}, task_id=f"header-{i}")
        assert bridge.prepare("local", task)["state"] == "created"
    assert len(control.queries.pending()) == 20
    control.cache = {"bridge": {"dispatcher_active": False}}
    endpoint = "/api/control/status?view=header"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.get(endpoint)).status_code == 401
        rpc.assert_not_called()
        async with control.status_lock:
            async with asyncio.timeout(3):
                responses = [await client.get(endpoint, headers=headers()) for _ in range(4)]
    assert all(r.status_code == 200 and r.headers["cache-control"] == "no-store" for r in responses)
    failed, recovered, maintenance, missing = [r.json() for r in responses]
    assert failed == {
        "bridge": {"error": True},
        "busy": {"tasks": 1, "message_jobs": 0, "team_work": 0},
        "maintenance": False,
        "pending_count": 25,
    }
    assert recovered["bridge"] == {"dispatcher_active": True}
    assert maintenance["maintenance"] is True
    assert maintenance["bridge"] == {"dispatcher_active": False}
    assert missing["bridge"] == {}
    assert rpc.await_count == 4
    bridge.tasks.approve("header-0")
    assert control.queries.pending_count() == 24
    assert all(
        c.args == ("bridge_health",) and c.kwargs == {"timeout": 3} for c in rpc.await_args_list
    )
    assert control.cache == {"bridge": {"dispatcher_active": False}}


@pytest.mark.asyncio
async def test_console_stays_up_while_bridge_status_is_inactive(bridge, monkeypatch):
    app = ApprovalConsole(operator_application(bridge), KEY)
    control = app.control_center.service

    async def no_processes():
        return []

    async def no_service(*args, **kw):
        return 1, "", "not loaded"

    async def unavailable(*args, **kw):
        raise BridgeError("unreachable", "Bridge is down")

    monkeypatch.setattr(control, "processes", no_processes)
    monkeypatch.setattr(control, "command", no_service)
    monkeypatch.setattr(control, "rpc", unavailable)
    result = await control.snapshot(fresh=True)
    assert not result["bridge"]["dispatcher_active"]
    assert next(s for s in result["services"] if s["id"] == "bridge")["state"] == "inactive"


@pytest.mark.asyncio
async def test_restart_refuses_active_work_and_never_kills_terminal(bridge, monkeypatch, tmp_path):
    path = tmp_path / "active-config.toml"
    path.write_text("data_dir=" + json.dumps(str(bridge.config.state_path)) + "\n")
    bridge.config._source_path = str(path)
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    control.operations.drain_timeout = 0
    loaded = load_config(str(path))

    async def health(*args, **kwargs):
        return {
            "operations": {"protocol": 1},
            "runtime": {
                **bridge.runtime,
                "config_sha256": loaded._source_sha256,
            },
        }

    monkeypatch.setattr(control, "rpc", health)
    task = request(arguments={"path": bridge.config.principals["local"].roots[0]})
    bridge.prepare("local", task)
    bridge.tasks.approve(task.task_id)
    bridge.store.claim("test-worker", 30)
    commands = []

    async def command(*args, **kw):
        commands.append(args)
        return 0, "", ""

    monkeypatch.setattr(control, "command", command)
    with pytest.raises(BridgeError, match="Auftrag"):
        await control.reload_bridge()
    assert not commands


@pytest.mark.asyncio
async def test_action_retry_does_not_start_a_second_process(bridge, monkeypatch):
    app = ApprovalConsole(operator_application(bridge), KEY)
    calls = []

    async def start(*args):
        calls.append(args)
        return {"state": "starting"}

    monkeypatch.setattr(app.control_center.service, "service_action", start)
    value = {"service": "bridge", "action": "start", "action_id": "same-click"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        a = await client.post("/api/control/action", headers=headers(), json=value)
        b = await client.post("/api/control/action", headers=headers(), json=value)
        assert a.json() == b.json() == {"state": "starting"}
        assert len(calls) == 1
        conflict = await client.post(
            "/api/control/action", headers=headers(), json={**value, "action": "restart"}
        )
        assert conflict.status_code == 409 and len(calls) == 1


@pytest.mark.asyncio
async def test_agent_card_endpoint_uses_fresh_cli_inventory_without_exposing_credentials(
    bridge, monkeypatch
):
    app = ApprovalConsole(operator_application(bridge), KEY)
    control = app.control_center.service
    bridge.config.agents.update(
        {
            "codex": AgentConfig(kind="codex", executable="/bin/echo", model="o3"),
            "claude": AgentConfig(kind="claude_code", executable="/bin/echo"),
            "qwen": AgentConfig(kind="qwen_acp", executable="/bin/echo", model="qwen3.8-flash"),
        }
    )

    async def snapshot(*, fresh=False):
        return {
            "observed_at": 1,
            "services": [
                {"id": "codex", "active": False, "installed": True, "state": "inactive"},
                {"id": "claude", "active": True, "installed": True, "state": "active"},
                {"id": "qwen", "active": False, "installed": True, "state": "inactive"},
            ],
        }

    async def rpc(tool, arguments):
        assert tool == "agent_inventory" and arguments == {}
        return {
            "cli_inventory": [
                {
                    "cli": "qwen",
                    "agent_id": "qwen",
                    "executable": str(Path("/bin/echo").resolve()),
                    "executable_runnable": True,
                    "version": "0.28.0",
                    "search_order": 0,
                    "probe_status": "observed",
                    "compatibility": {"status": "unsupported"},
                }
            ]
        }

    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        assert (await client.get("/api/cli")).status_code == 401
        response = await client.get("/api/cli", headers=headers())
    assert response.status_code == 200
    data = response.json()
    assert [agent["cli"] for agent in data["agents"]] == ["qwen"]
    qwen = data["agents"][0]
    assert (qwen["version"], qwen["compatibility"]["status"]) == ("0.28.0", "unsupported")
    assert "credential" not in json.dumps(data).lower()


async def test_cold_cli_cards_overlap_status_and_share_one_live_inventory(bridge, monkeypatch):
    app = ApprovalConsole(operator_application(bridge), KEY)
    control = app.control_center.service
    status_started = asyncio.Event()
    inventory_started = asyncio.Event()
    requests_started = 0

    async def snapshot(*, fresh=False):
        nonlocal requests_started
        requests_started += 1
        if requests_started == 2:
            status_started.set()
        await inventory_started.wait()
        return {"services": []}

    async def inventory(tool, arguments):
        assert tool == "agent_inventory" and arguments == {}
        inventory_started.set()
        await status_started.wait()
        return {"cli_inventory": []}

    rpc = AsyncMock(side_effect=inventory)
    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        async with asyncio.timeout(2):
            browser, desktop = await asyncio.gather(
                client.get("/api/cli?fresh=1", headers=headers()),
                client.get("/api/cli", headers=headers()),
            )
        assert browser.json() == desktop.json()
        assert browser.json()["cli_inventory_available"] is True
        rpc.assert_awaited_once()

        rpc.side_effect = BridgeError("peer_unknown", "Fixture timeout")
        failed = (await client.get("/api/cli", headers=headers())).json()
        assert failed["cli_inventory_available"] is False
        assert failed["inventory_error"] == "peer_unknown"

        rpc.side_effect = None
        rpc.return_value = {"cli_inventory": []}
        recovered = (await client.get("/api/cli", headers=headers())).json()
        assert recovered["cli_inventory_available"] is True
        assert rpc.await_count == 3


@pytest.mark.asyncio
async def test_agent_cards_group_installations_and_keep_profile_actions(
    bridge, monkeypatch, tmp_path
):
    monkeypatch.setattr("kirabridge.operator_control.sys", SimpleNamespace(platform="darwin"))
    app = ApprovalConsole(operator_application(bridge), KEY)
    control = app.control_center.service
    bridge.config.agents.clear()
    from kirabridge.agent_manager.cli_versions import inventory

    def binary(name, *, runnable=True):
        path = tmp_path / name
        path.write_text("#!/bin/sh\nprintf 'version 1.0.0\\n'\n")
        path.chmod(0o700 if runnable else 0o600)
        return str(path)

    qwen = binary("qwen")
    claude = binary("claude")
    profiles = {
        "qwen": AgentConfig(kind="qwen_acp", executable=str(tmp_path / "vanished")),
        "qwen_review": AgentConfig(kind="qwen_acp", executable=qwen, model="review-model"),
        "claude_code": AgentConfig(kind="claude_code", executable=claude, model="sonnet"),
        "claude_acp": AgentConfig(kind="claude_acp", executable=claude),
        "pap-worker": AgentConfig(kind="acp_pap", executable=binary("private-name-wrapper")),
        "codex": AgentConfig(kind="codex", executable=binary("codex", runnable=False)),
        "remote": AgentConfig(kind="openrouter_api", executable=binary("remote-wrapper")),
    }
    bridge.config.agents.update(profiles)
    binary("aider")
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(control, "snapshot", AsyncMock(return_value={"services": []}))
    rows = await inventory(profiles, list(profiles), {"qwen"})
    monkeypatch.setattr(control, "rpc", AsyncMock(return_value={"cli_inventory": rows}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        data = (await client.get("/api/cli", headers=headers())).json()

    groups = {group["cli"]: group for group in data["cli_cards"]}
    assert set(groups) == {"aider", "claude", "pap-worker", "qwen"}
    assert groups["qwen"]["profiles"] == ["qwen_review"]
    assert groups["qwen"]["fallback"] == "qwen_review"
    assert groups["claude"]["profiles"] == ["claude_acp", "claude_code"]
    assert len(groups["claude"]["installations"]) == 1
    assert {row["cli"] for row in rows} == {*groups, "codex"}
    agents = {profile["id"]: profile for profile in data["agents"]}
    assert agents["qwen_review"]["model"] == "review-model"
    assert agents["qwen_review"]["launch_choices"] == {}
    assert agents["claude_acp"]["launch_choices"] == {}
    assert groups["claude"]["fallback"] == "claude_code"
    assert agents["claude_code"]["launch_choices"]["model"] == ["configured", "cli-default"]
    assert agents["claude_code"]["launch_block"] is None
    assert agents["claude_acp"]["launch_block"] is None
    aider = agents[groups["aider"]["fallback"]]
    assert aider["installed"] and not aider["configured"] and not aider["active"]
    assert aider["launch_choices"] == {}
    assert groups["pap-worker"]["profiles"] == ["pap-worker"]


@pytest.mark.asyncio
async def test_agent_card_launch_options_are_restricted_and_applied_to_visible_terminal(
    bridge, monkeypatch
):
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    config = bridge.config
    config.agents["claude_review"] = AgentConfig(
        kind="claude_code", executable="/bin/echo", model="sonnet"
    )
    monkeypatch.setattr(control, "config", lambda: config)

    async def snapshot(**_):
        return {"services": [{"id": "claude_review", "active": False}]}

    captured = {}

    async def rpc(tool, arguments):
        captured.update(tool=tool, arguments=arguments)
        return {"state": "completed", "message": "Terminal geöffnet"}

    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    await control.service_action(
        "claude_review",
        "start",
        "family-card-start",
        launch_options={"model": "configured", "effort": "high", "permission": "plan"},
    )
    argv = captured["arguments"]["argv"]
    assert captured["tool"] == "session_open"
    assert argv[0] == "/bin/echo"
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--effort") + 1] == "high"
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert "bypassPermissions" not in argv
    await control.service_action(
        "claude_review",
        "start",
        "family-card-default",
        launch_options={"model": "cli-default", "effort": "default", "permission": "policy"},
    )
    assert captured["arguments"]["argv"] == ["/bin/echo"]
    with pytest.raises(BridgeError, match="Modell"):
        await control.service_action(
            "claude_review",
            "start",
            "family-card-invalid-model",
            launch_options={"model": "arbitrary-model"},
        )
    with pytest.raises(BridgeError, match="Denkstufe"):
        await control.service_action(
            "claude_review",
            "start",
            "family-card-invalid",
            launch_options={"model": "configured", "effort": "turbo", "permission": "policy"},
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "command"),
    [
        ("claude_acp", "claude-agent-acp"),
        ("opencode_acp", "opencode"),
        ("qwen_acp", "qwen-acp-wrapper"),
    ],
)
async def test_acp_profile_rejects_visible_start_before_window_grant(
    bridge, monkeypatch, tmp_path, kind, command
):
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    executable = tmp_path / command
    executable.write_text("#!/bin/sh\nexit 1\n")
    executable.chmod(0o700)
    agent_id = "qwen" if kind == "qwen_acp" else "profile"
    bridge.config.agents[agent_id] = AgentConfig(
        kind=kind, executable=str(executable), model="configured-model"
    )
    monkeypatch.setattr(
        control,
        "snapshot",
        AsyncMock(return_value={"services": [{"id": agent_id, "active": False}]}),
    )
    rpc, grant = AsyncMock(), AsyncMock()
    monkeypatch.setattr(control, "rpc", rpc)
    monkeypatch.setattr(control, "grant_window", grant)
    with pytest.raises(BridgeError) as caught:
        await control.service_action(
            agent_id, "start", "unsupported-acp", launch_options={"model": "configured"}
        )
    assert caught.value.code == "visible_launch_unsupported"
    rpc.assert_not_called()
    grant.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("bridge_tools", [False, True])
@pytest.mark.parametrize("platform", ["darwin", "linux"])
async def test_shared_executable_start_checks_actual_argv0(
    bridge, monkeypatch, tmp_path, bridge_tools, platform
):
    monkeypatch.setattr("kirabridge.operator_control.sys", SimpleNamespace(platform=platform))
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    executable = tmp_path / "opencode"
    executable.symlink_to("/bin/echo")
    bridge.config._source_path = str(tmp_path / "config.toml")
    monkeypatch.setattr(control, "config", lambda: bridge.config)
    bridge.config.agents.update(
        opencode=AgentConfig(
            kind="opencode",
            executable=str(executable),
            model="provider/model",
            bridge_tools=bridge_tools,
        ),
        opencode_acp=AgentConfig(kind="opencode_acp", executable="/bin/echo"),
    )
    monkeypatch.setattr(
        control,
        "snapshot",
        AsyncMock(
            return_value={"services": [{"id": "opencode", "active": False}]},
        ),
    )
    monkeypatch.setattr(control, "grant_window", Mock(return_value="fixture"))
    monkeypatch.setattr(control, "rpc", AsyncMock(return_value={"state": "completed"}))
    if bridge_tools:
        await control.service_action("opencode", "start", "wrapped")
        assert control.rpc.call_args.args[1]["argv"][0] == "/usr/bin/env"
        assert bridge.sessions._started_agent(["/usr/bin/env"]) is None
    elif platform == "darwin":
        await control.service_action("opencode", "start", "shared")
        tool, payload = control.rpc.call_args.args
        assert tool == "task_request"
        request = payload["request"]
        assert request["task_id"] == "control-shared"
        assert request["operation"] == "session.open"
        assert request["arguments"]["argv"] == [str(executable), "--model", "provider/model"]
        principal, task_id, granted = control.grant_window.call_args.args
        assert principal == "local" and task_id == request["task_id"]
        assert request["arguments"]["launch_profile"] == granted.launch_profile.model_dump()
        assert granted.launch_profile.id == "opencode"
        assert granted.launch_profile.executable == str(executable.resolve())
        assert request["arguments"]["window_authorization"] == "fixture"
    else:
        with pytest.raises(BridgeError) as caught:
            await control.service_action("opencode", "start", "shared")
        assert caught.value.code == "visible_target_ambiguous"
        control.grant_window.assert_not_called()
        control.rpc.assert_not_called()
    with pytest.raises(BridgeError) as caught:
        bridge.sessions._started_agent([str(executable)])
    assert caught.value.code == "visible_target_ambiguous"


@pytest.mark.asyncio
async def test_terminal_start_keeps_configured_local_model_and_bridge(bridge, monkeypatch):
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    config = bridge.config
    config._source_path = "/private/config.toml"
    config.principals["local"].permission_level = "full"
    config.agents["opencode"] = AgentConfig(
        kind="opencode",
        executable="/bin/echo",
        model="ollama/local-model:latest",
        base_url="http://127.0.0.1:11434/v1",
        bridge_tools=True,
    )
    monkeypatch.setattr(control, "config", lambda: config)

    async def snapshot(**kw):
        return {"services": [{"id": "opencode", "active": False}]}

    captured = {}

    async def rpc(tool, arguments):
        captured.update(tool=tool, arguments=arguments)
        return {"state": "completed"}

    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    await control.service_action("opencode", "start", "model-start")
    assert captured["tool"] == "session_open"
    argv = captured["arguments"]["argv"]
    settings = json.loads(
        next(a.split("=", 1)[1] for a in argv if a.startswith("OPENCODE_CONFIG_CONTENT="))
    )
    assert settings["model"] == "ollama/local-model:latest"
    assert settings["provider"]["ollama"]["options"]["baseURL"] == "http://127.0.0.1:11434/v1"
    assert "opencode" in settings["mcp"]["kirabridge"]["command"]
    assert argv[argv.index("-u") + 1] == config.agents["opencode"].api_key_env
    assert argv[-2:] == ["--model", "ollama/local-model:latest"]
    await control.service_action(
        "opencode", "start", "default-model-start", launch_options={"model": "cli-default"}
    )
    argv = captured["arguments"]["argv"]
    settings = json.loads(
        next(a.split("=", 1)[1] for a in argv if a.startswith("OPENCODE_CONFIG_CONTENT="))
    )
    assert "model" not in settings and "--model" not in argv
    assert "ollama" in settings["provider"]


@pytest.mark.asyncio
async def test_protocol_uses_event_time_state_not_later_completion(bridge):
    app = ApprovalConsole(operator_application(bridge), KEY)
    path = bridge.config.principals["local"].roots[0]
    task = request(arguments={"path": path})
    bridge.prepare("local", task)
    bridge.tasks.approve(task.task_id)
    bridge.store.claim("test-worker", 30)
    bridge.store.transition(task.task_id, State.RUNNING, {"started": True}, owner="test-worker")
    bridge.store.transition(
        task.task_id,
        State.COMPLETED,
        {"ended": True},
        result={"text": "real result"},
        owner="test-worker",
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        data = (await client.get("/api/control/protocol", headers=headers())).json()
    records = [e for e in data["entries"] if e.get("task")]
    early = [
        e for e in records if e["task"]["state"] in {"created", "queued", "accepted", "running"}
    ]
    assert early and all(e["task"]["result"] is None for e in early)
    assert any(
        e["task"]["state"] == "completed" and e["task"]["result"] == {"text": "real result"}
        for e in records
    )


def test_all_agents_can_exchange_messages_even_with_ask_level(bridge, config):
    names = ["chatgpt", "grok_app", "codex", "grok", "claude", "gemini", "copilot", "opencode"]
    for name in names:
        config.principals[name] = PrincipalConfig(
            permission_level="ask",
            approval_mode="manual",
            capabilities=["message.send", "message.read", "message.ack"],
            message_peers=[other for other in names if other != name],
        )
    for sender in names:
        for recipient in names:
            if sender == recipient:
                continue
            conversation = sender + "-" + recipient
            sent = bridge.messages.send(
                sender,
                MessageSend(
                    recipient=recipient,
                    body="probe go-go-go" if sender in {"chatgpt", "grok_app"} else "probe",
                    kind="note",
                    conversation_id=conversation,
                    idempotency_key=conversation,
                ),
            )
            received = bridge.messages.get(recipient, sent["id"])
            assert received["sender"] == sender and received["recipient"] == recipient
            assert received["body"] == sent["body"]
            assert received["processing_route"] == "history_only"
            assert not bridge.messages.receive(recipient, conversation_id=conversation)["messages"]
            with pytest.raises(BridgeError) as exc:
                bridge.messages.ack(recipient, sent["id"], "no-issued-receipt")
            assert exc.value.code == "receipt_conflict"
            assert bridge.messages.get(recipient, sent["id"])["acknowledged"] is None


def test_full_grant_does_not_keep_hidden_state_directory_exclusion(bridge, config):
    from kirabridge.read_query import ReadQuery, read_query
    from kirabridge.readiness import ReadinessInput, readiness

    marker = config.state_path / "operator-access-test.txt"
    marker.write_text("operator full grant")
    policy = config.principals["local"]
    policy.roots = policy.read_roots = ["/"]
    policy.allow_any_executable = True
    with pytest.raises(BridgeError, match="Bridge state"):
        read_query(bridge, "local", ReadQuery(operation="file.read", path=str(marker)))
    policy.permission_level = "full"
    actual = read_query(bridge, "local", ReadQuery(operation="file.read", path=str(marker)))
    assert "operator full grant" in str(actual)
    assert readiness(bridge, "local", ReadinessInput(read_paths=[str(marker)]))["read_path_checks"][
        0
    ]["ok"]


def test_cached_dispatch_true_never_falls_back_to_external_mail(bridge, config):
    for name, other in [("codex", "chatgpt"), ("chatgpt", "codex")]:
        config.principals[name] = PrincipalConfig(
            permission_level="full",
            approval_mode="automatic",
            capabilities=["message.send", "message.read", "message.ack"],
            message_peers=[other],
        )
    sent = bridge.messages.send(
        "codex",
        MessageSend(
            recipient="chatgpt",
            conversation_id="cached-client",
            idempotency_key="cached-client",
            body="reply for the active client",
            dispatch=True,
        ),
    )
    assert sent["processing_route"] == "history_only" and sent["processing"] is None
    assert sent["delivery"] == {"status": "history_only", "automatic_retry": False}
    assert not bridge.messages.receive("chatgpt")["messages"]
    received = bridge.messages.get("chatgpt", sent["id"])
    assert received["id"] == sent["id"] and received["body"] == sent["body"]
    assert received["delivered"] is None and received["acknowledged"] is None


@pytest.mark.asyncio
async def test_reconnect_keeps_existing_gateway_and_url(bridge, monkeypatch):
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    reloaded = []

    async def reload():
        reloaded.append(True)
        return {"runtime": {"pid": 123}}

    async def no_gateway_restart(*args, **kwargs):
        raise AssertionError("The existing tunnel must remain running")

    monkeypatch.setattr(control, "reload_bridge", reload)
    monkeypatch.setattr(control, "command", no_gateway_restart)
    result = await control.service_action("grok_app", "restart", "reconnect")
    assert result["state"] == "reconnected" and result["gateway_preserved"]
    assert reloaded == [True]


def test_status_snapshot_names_the_installed_release_for_the_footer(tmp_path):
    import json as _json

    import kirabridge
    from kirabridge import operator_control

    identity = operator_control.release_identity()
    assert identity["version"] == kirabridge.__version__
    # A development checkout has no installed release commit.
    assert identity["source_commit"] is None

    from kirabridge.platform_adapters.macos import system_identity

    release = tmp_path / "0.0.0-abc"
    package = release / "source/.venv/lib/python3.11/site-packages/kirabridge"
    package.mkdir(parents=True)
    (release / "release.json").write_text(_json.dumps({"source_commit": "a" * 40}))
    assert system_identity.installed_source_commit(package) == "a" * 40


def test_control_center_footer_shows_a_small_version_tag():
    from pathlib import Path as _Path

    assets = _Path(__file__).parents[1] / "src/kirabridge/console_assets"
    html = (assets / "center.html").read_text()
    script = (assets / "center.js").read_text()
    css = (assets / "center.css").read_text()
    assert '<span id="footer-version" class="version-tag" hidden></span>' in html
    assert script.startswith('"use strict";') and "renderVersion(data);" in script
    assert ".version-tag{" in css
    # On small screens only the hint is hidden; the version stays visible.
    assert ".app-footer .footer-hint{display:none}" in css
    assert ".app-footer>span:last-child{display:none}" not in css


def test_kiros_card_observes_process_without_claiming_a_terminals_target():
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node required to execute the control-center card script")
    source = (Path(__file__).parents[1] / "src/kirabridge/console_assets/center.js").read_text()
    status = source[
        source.index("function agentActivity") : source.index("function coordinatorAction")
    ]
    start = source[
        source.index("function startAgent") : source.index("function requestCoordinatorHandoff")
    ]
    fixture = (
        r"""
const assert = require("node:assert/strict");
let statusError = false, statusData = null, agentError = false, agentCatalog = null;
let agentInventoryLoading = false, agentLoad = null;
let language = 0, requests = 0, lastNotice = "";
const startingAgents = new Set(), uncertainLaunches = new Set();
const localized = (...words) => words[language];
const uuid = () => "synthetic";
const refresh = async () => {}, loadAgentCards = async () => {};
const updateAgentCardStatuses = () => {}, notice = (value) => { lastNotice = value; };
const perform = (operation) => operation();
const api = async () => {
    requests++;
    return {state: "active", existing_session_preserved: true};
};
"""
        + status
        + start
        + r"""
const agents = ["kiros", "qwen", "codex"].map(cli => ({
    id: cli, cli, configured: true, installed: true, launch_choices: {model: ["configured"]},
}));
(async () => {
    for (language = 0; language < 2; language++) {
        const [kiros, ...other] = agents;
        const observed = localized("KirOS-Prozess beobachtet", "KirOS process observed");
        const reason = localized(
            "KirOS läuft. Prüfe den KirOS-Tab oder eine bereits sichtbare Sitzung.",
            "KirOS is running. Check the KirOS tab or an existing visible session.");
        statusData = {services: agents.map(agent => ({id: agent.id, active: true}))};
        const before = requests;
        assert.deepEqual(agentStatus(kiros), ["neutral", observed]);
        assert.equal(launchReason(kiros), reason);
        await startAgent(kiros, {});
        assert.equal(requests, before);
        for (const agent of other) {
            assert.deepEqual(agentStatus(agent), ["success", localized("Aktiv", "Active")]);
            assert.match(launchReason(agent), /Terminals/);
        }
        statusData.services[0].active = false;
        await startAgent(kiros, {});
        assert.equal(requests, before + 1);
        assert.equal(lastNotice, reason);
        statusData.services[1].active = false;
        await startAgent(other[0], {});
        assert.match(lastNotice, /Terminals/);
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
    )
    subprocess.run([node, "-e", fixture], check=True)


@pytest.mark.asyncio
async def test_kiros_card_offers_kirabridge_models_and_file_tools(bridge, monkeypatch, tmp_path):
    from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS, OPENROUTER_TOOL_MODELS
    from kirabridge.operator_control import kiros_session, visible_launch_choices

    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    config = bridge.config
    executable = tmp_path / "kiros"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    workdir = tmp_path / "kiros-work"
    workdir.mkdir()
    config.agents["kiros"] = AgentConfig(kind="kiros", executable=str(executable))
    config.agents["openrouter"] = AgentConfig(
        kind="openrouter_api",
        model=sorted(OPENROUTER_FREE_MODELS & OPENROUTER_TOOL_MODELS)[0],
        bridge_tools=True,
        allow_local_tools=True,
        openrouter_mcp_operations=["file.read", "file.write"],
    )
    config.team.workers["kiros"] = TeamWorkerConfig(agent="kiros", cwd=str(workdir))
    choices = visible_launch_choices("kiros", config.agents["kiros"], config.agents)
    assert choices["model"][0] == "cli-default"
    assert set(choices["model"][1:]) == set(OPENROUTER_FREE_MODELS)
    assert choices["effort"] == ["default"] and choices["permission"] == ["policy", "tools"]
    monkeypatch.setattr(control, "config", lambda: config)

    async def snapshot(**_):
        return {"services": [{"id": "kiros", "active": False}]}

    captured = {}

    async def rpc(tool, arguments):
        captured.update(tool=tool, arguments=arguments)
        return {"state": "completed"}

    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    tool_model = sorted(OPENROUTER_FREE_MODELS & OPENROUTER_TOOL_MODELS)[0]
    await control.service_action(
        "kiros", "start", "kiros-card", launch_options={"model": tool_model, "permission": "tools"}
    )
    assert captured["arguments"]["argv"] == [str(executable), "--model", tool_model, "--tools"]
    assert captured["arguments"]["cwd"] == str(workdir)
    await control.service_action("kiros", "start", "kiros-default", launch_options={})
    assert captured["arguments"]["argv"] == [str(executable)]
    no_tools = sorted(OPENROUTER_FREE_MODELS - OPENROUTER_TOOL_MODELS)
    if no_tools:
        with pytest.raises(BridgeError, match="Dateiwerkzeuge"):
            await control.service_action(
                "kiros",
                "start",
                "kiros-no-tools",
                launch_options={"model": no_tools[0], "permission": "tools"},
            )
    with pytest.raises(BridgeError, match="Modell"):
        await control.service_action(
            "kiros", "start", "kiros-unknown", launch_options={"model": "openai/unknown"}
        )
    python = "/usr/local/Cellar/python@3.11/x/Python.app/Contents/MacOS/Python"
    assert kiros_session([python, "/r/.venv/bin/kiros"])
    assert kiros_session([python, "/r/.venv/bin/kiros", "--model", "x", "--tools"])
    assert not kiros_session([python, "/r/.venv/bin/kiros", "--version"])
    assert not kiros_session([python, "/r/.venv/bin/kiros", "mcp", "tools"])
    assert not kiros_session(["/bin/sh", "/r/.venv/bin/kiros"])


@pytest.mark.asyncio
async def test_card_start_gives_the_cli_its_own_session(bridge, monkeypatch, tmp_path):
    control = ApprovalConsole(operator_application(bridge), KEY).control_center.service
    config = bridge.config
    executable = tmp_path / "claude"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    config.agents["claude"] = AgentConfig(
        kind="claude_code", executable=str(executable), bridge_tools=True
    )
    config.principals["claude"] = config.principals["local"].model_copy(deep=True)
    config._source_path = str(tmp_path / "config.toml")
    monkeypatch.setattr(control, "config", lambda: config)

    async def snapshot(**_):
        return {"services": [{"id": "claude", "active": False}]}

    calls = []

    async def rpc(tool, arguments):
        calls.append((tool, arguments))
        if tool == "session_issue":
            return {"session": "claude#7", "file": str(tmp_path / "claude-7.json")}
        return {"state": "completed"}

    monkeypatch.setattr(control, "snapshot", snapshot)
    monkeypatch.setattr(control, "rpc", rpc)
    await control.service_action("claude", "start", "claude-session", launch_options={})
    assert calls[0] == (
        "session_issue",
        {
            "principal_name": "claude",
            "agent": "claude",
            "launch_task_id": "control-claude-session",
        },
    )
    assert calls[-1][1]["task_id"] == calls[0][1]["launch_task_id"]
    argv = calls[-1][1]["argv"]
    servers = json.loads(argv[argv.index("--mcp-config") + 1])
    assert servers["mcpServers"]["kirabridge"]["env"] == {
        "KIRABRIDGE_SESSION_FILE": str(tmp_path / "claude-7.json")
    }
    assert not any("key" in item for item in argv)

    async def refused(tool, arguments):
        return {"error": {"code": "forbidden"}} if tool == "session_issue" else {}

    monkeypatch.setattr(control, "rpc", refused)
    with pytest.raises(BridgeError) as failed:
        await control.service_action("claude", "start", "claude-no-session", launch_options={})
    assert failed.value.code == "session_issue_failed"


@pytest.mark.asyncio
async def test_kira_wake_is_bound_to_profile_and_requires_authenticated_origin(bridge):
    from kirabridge.kira_wake import agent_preferences

    bridge.config.agents.update(
        {name: AgentConfig(kind="codex", executable="codex") for name in ("left", "right")}
    )
    app = ApprovalConsole(operator_application(bridge), KEY)
    payload = {"agent_id": "left", "enabled": True}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        route = "/api/cli/wake"
        assert (await client.post(route, json=payload)).status_code == 401
        result = await client.post(route, headers=headers(), json=payload)
        assert result.status_code == 200 and result.json() == payload
        assert agent_preferences(bridge.config) == {"left": True}
        for invalid in ({"enabled": 1}, {"agent_id": "absent"}, {"chat": "arbitrary"}):
            result = await client.post(route, headers=headers(), json=payload | invalid)
            assert result.status_code == 400
        assert agent_preferences(bridge.config) == {"left": True}
        result = await client.post(route, headers=headers(), json=payload | {"enabled": False})
        assert result.status_code == 200
        assert agent_preferences(bridge.config) == {"left": False}
