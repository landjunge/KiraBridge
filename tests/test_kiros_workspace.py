"""Family launcher contracts for configured CLIs and exact KiraBridge sessions."""

import json
import stat
import sys
import tomllib
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import kiros_workspace as workspace
from kirabridge.bridge_core.config import AgentConfig, Config, PrincipalConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.session_identity import ENVIRONMENT, credential_path


@pytest.fixture
def launch_config(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    work = root / "work"
    monkeypatch.setattr(workspace.paths, "application_work_dir", lambda app: work / app)
    executable = root / "installed program"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    agents = {}
    for name, kind in (
        ("claude", "claude_code"),
        ("codex", "codex"),
        ("kiros", "kiros"),
        ("qwen", "qwen_acp"),
    ):
        configured_path = root / name
        configured_path.symlink_to(executable)
        agents[name] = AgentConfig(kind=kind, executable=str(configured_path), bridge_tools=True)
    config = Config(
        data_dir=str(root / "bridge"),
        principals={name: PrincipalConfig() for name in ("local", "claude", "codex", "kiros")},
        agents=agents,
    )
    config._source_path = str(root / "bridge config.toml")
    return config, executable, work


@pytest.mark.parametrize("cli", ["claude", "codex"])
async def test_linked_team_launch_and_release_use_the_exact_session(launch_config, cli):
    config, executable, work = launch_config
    team = uuid4()
    bridge_team = "test-team"
    session = f"{cli}#3"
    session_file = str(credential_path(config.data_dir, session))
    calls = []

    async def daemon(tool, arguments, daemon_config):
        assert daemon_config is config
        calls.append((tool, arguments))
        if tool == "team_context":
            return {"team": {"id": bridge_team}, "messages": [], "work": []}
        if tool == "session_issue":
            return {"principal": cli, "session": session, "file": session_file}
        assert tool == "session_end"
        return {"session": session, "ended": True}

    prepared = await workspace.prepare(
        cli, "chosen-model-v1", team, "/unused/kiros", config, team_id=bridge_team, call=daemon
    )
    assert prepared["executable"] == str(executable)
    expected_directory = work / "KirOS" / str(team)
    assert prepared["directory"] == str(expected_directory)
    assert expected_directory.is_dir()
    if sys.platform != "win32":
        assert stat.S_IMODE(expected_directory.stat().st_mode) == 0o700
    assert prepared["session"] == session
    assert prepared["environment"][ENVIRONMENT] == session_file
    assert calls[:2] == [
        ("team_context", {"team_id": bridge_team}),
        ("session_issue", {"principal_name": cli, "agent": cli}),
    ]

    model_flag, model, *arguments = prepared["arguments"]
    assert (model_flag, model) == ("--model", "chosen-model-v1")
    if cli == "claude":
        flag, encoded = arguments
        assert flag == "--mcp-config"
        bridge = json.loads(encoded)["mcpServers"]["kirabridge"]
    else:
        settings = list(zip(arguments[::2], arguments[1::2], strict=True))
        assert [flag for flag, _ in settings] == ["-c"] * 3
        bridge = tomllib.loads("\n".join(text for _, text in settings))["mcp_servers"]["kirabridge"]
    assert bridge["command"] == sys.executable
    assert bridge["args"] == [
        "-B",
        "-m",
        "kirabridge.cli",
        "--config",
        config._source_path,
        "--principal",
        cli,
        "connect",
    ]
    assert bridge["env"] == {ENVIRONMENT: session_file}

    assert await workspace.end(session, config, call=daemon) == {"session": session, "ended": True}
    assert calls[-1] == ("session_end", {"session_id": session})


async def test_kiros_prefers_the_attested_bundle_and_passes_session_file(launch_config, tmp_path):
    config, _, _ = launch_config
    bundled = tmp_path.resolve() / "bundled-kiros"
    bundled.write_text("#!/bin/sh\nexit 0\n")
    bundled.chmod(0o700)
    session = "kiros#4"
    session_file = str(credential_path(config.data_dir, session))

    async def daemon(tool, arguments, _):
        assert tool == "session_issue" and arguments["principal_name"] == "kiros"
        return {"principal": "kiros", "session": session, "file": session_file}

    prepared = await workspace.prepare("kiros", None, uuid4(), str(bundled), config, call=daemon)
    assert prepared["executable"] == str(bundled)
    assert prepared["arguments"] == ["--session-file", session_file]
    assert prepared["session"] == session and prepared["environment"][ENVIRONMENT] == session_file


async def test_cli_without_principal_does_not_issue_a_session(launch_config):
    config, executable, work = launch_config

    async def unexpected(*_):
        pytest.fail("Unlinked CLI launch called the daemon")

    team = uuid4()
    prepared = await workspace.prepare(
        "qwen", "model/name", team, "/unused/kiros", config, call=unexpected
    )
    assert prepared == {
        "executable": str(executable),
        "arguments": ["--model", "model/name"],
        "directory": str(work / "KirOS" / str(team)),
        "environment": {},
        "session": None,
    }


@pytest.mark.parametrize("field", ["session", "principal", "file"])
async def test_mismatched_daemon_receipt_is_not_a_launch(launch_config, field):
    config, _, _ = launch_config
    session = "codex#3"
    receipt = {
        "session": session,
        "principal": "codex",
        "file": str(credential_path(config.data_dir, session)),
    }
    receipt[field] = {"session": "claude#3", "principal": "local", "file": "/elsewhere"}[field]

    async def daemon(tool, *_):
        assert tool == "session_issue"
        return receipt

    with pytest.raises(BridgeError) as error:
        await workspace.prepare("codex", None, uuid4(), "/unused/kiros", config, call=daemon)
    assert error.value.code == "identity_unavailable"


async def test_unavailable_link_creates_no_session(launch_config):
    config, _, _ = launch_config

    async def daemon(tool, *_):
        assert tool == "team_context"
        raise BridgeError("not_found", "test Team")

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(
            "codex", None, uuid4(), "/unused/kiros", config, team_id="missing-team", call=daemon
        )
    assert error.value.code == "team_unavailable"


@pytest.mark.parametrize(
    ("cli", "model", "error_code"),
    [
        ("codex", "--wrong", "model_invalid"),
        ("codex", None, "executable_unavailable"),
        ("grok", None, "profile_unavailable"),
    ],
)
async def test_invalid_profiles_cannot_launch(launch_config, cli, model, error_code):
    config, _, _ = launch_config
    config.agents["codex"].executable = str(Path("relative") / "codex")

    async def unexpected(*_):
        pytest.fail("Invalid launch called the daemon")

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(cli, model, uuid4(), "/unused/kiros", config, call=unexpected)
    assert error.value.code == error_code


@pytest.mark.parametrize(
    ("cli", "executable_name"), [("claude", "claude-agent-acp"), ("codex", "qwen")]
)
async def test_non_interactive_or_different_cli_is_not_started(launch_config, cli, executable_name):
    config, executable, _ = launch_config
    mismatched = executable.parent / executable_name
    if not mismatched.exists():
        mismatched.symlink_to(executable)
    config.agents[cli].executable = str(mismatched)

    async def unexpected(*_):
        pytest.fail("A non-interactive profile called the daemon")

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(cli, None, uuid4(), "/unused/kiros", config, call=unexpected)
    assert error.value.code == "profile_unavailable"


async def test_real_gateway_issues_two_active_sessions_and_revokes_only_one(
    launch_config,
    http_bridge,  # noqa: F811 -- imported HTTP fixture
    monkeypatch,
):
    profiles, _, _ = launch_config
    bridge, _ = http_bridge
    config = bridge.config
    config.agents["codex"] = profiles.agents["codex"]
    config._source_path = profiles._source_path
    config.principals["codex"] = PrincipalConfig(token_env="KIROS_WORKSPACE_CODEX_TEST_TOKEN")
    monkeypatch.setenv("KIROS_WORKSPACE_CODEX_TEST_TOKEN", "synthetic-codex-" + "a" * 32)
    monkeypatch.delenv(ENVIRONMENT, raising=False)
    team = uuid4()

    first = await workspace.prepare("codex", None, team, "/unused/kiros", config)
    first_file = Path(first["environment"][ENVIRONMENT])
    assert first_file == credential_path(config.data_dir, first["session"])
    assert first_file.is_file()
    monkeypatch.setenv(ENVIRONMENT, str(first_file))
    async with MCPClientPool() as clients:
        await clients.connect(peer(config, "codex"))
        identity = (await clients.call("daemon", "session_whoami", {})).structuredContent
        assert first["session"]
        assert identity == {
            "session": first["session"],
            "principal": "codex",
            "team_expected_sender_v1": True,
            "tollgate_budget_resume_v1": True,
        }
        assert identity["team_expected_sender_v1"] is True
        assert identity["tollgate_budget_resume_v1"] is True

    second = await workspace.prepare("codex", None, team, "/unused/kiros", config)
    assert first["session"] != second["session"]
    result = await workspace.end(first["session"], config)
    assert result == {"session": first["session"], "ended": True}
    assert not first_file.exists()
    assert Path(second["environment"][ENVIRONMENT]).is_file()
    states = {
        row["id"]: row["state"]
        for row in bridge.store.db.execute("SELECT id,state FROM host_sessions")
    }
    assert states == {first["session"]: "ended", second["session"]: "active"}


class FakeRegistry:
    def __init__(self):
        self.registered = []
        self.unregistered = []

    def register_external(self, record):
        self.registered.append(record)
        return record

    claim_external = register_external

    def read_registry(self):
        return list(self.registered)

    def find_active(self, records, team, member):
        return None

    def unregister(self, session_id):
        self.unregistered.append(session_id)
        return True


@pytest.fixture
def fake_registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setattr(workspace, "_host_registry", lambda: fake)
    return fake


@pytest.fixture
def saved_member(monkeypatch):
    team, member = uuid4(), str(uuid4())
    state = {"teams": [{"id": str(team).upper(), "members": [{"id": member}]}]}
    read = workspace._saved_model_access
    monkeypatch.setattr(
        workspace, "_saved_model_access", lambda t, m: read(t, m, load_workspace=lambda: state)
    )
    return team, member


async def test_prepare_shares_identity_and_end_releases_it(
    launch_config, fake_registry, saved_member
):
    config, _, _ = launch_config
    team, member_id = saved_member
    session = "codex#3"
    session_file = str(credential_path(config.data_dir, session))

    async def daemon(tool, arguments, _):
        if tool == "session_issue":
            return {"principal": "codex", "session": session, "file": session_file}
        assert tool == "session_end"
        return {"session": session, "ended": True}

    prepared = await workspace.prepare(
        "codex", None, team, "/unused/kiros", config, member_id=member_id, call=daemon
    )
    assert prepared["session"] == session
    (record,) = fake_registry.registered
    assert record["id"] == session and record["bridge_session"] == session
    assert record["owner"] == "swift" and record["member_id"] == member_id
    assert record["team_id"] == str(team) and record["cli"] == "codex"

    await workspace.end(session, config, call=daemon)
    assert fake_registry.unregistered == [session]


async def test_prepare_owner_python_is_recorded_for_the_host(
    launch_config, fake_registry, saved_member
):
    config, _, _ = launch_config
    session = "codex#4"
    session_file = str(credential_path(config.data_dir, session))

    async def daemon(tool, *_):
        assert tool == "session_issue"
        return {"principal": "codex", "session": session, "file": session_file}

    await workspace.prepare(
        "codex",
        None,
        saved_member[0],
        "/unused/kiros",
        config,
        member_id=saved_member[1],
        owner="python",
        call=daemon,
    )
    (record,) = fake_registry.registered
    assert record["owner"] == "python" and record["id"] == session


@pytest.mark.parametrize("concurrent", [False, True])
async def test_prepare_never_launches_a_second_owner(
    launch_config, monkeypatch, concurrent, saved_member
):
    config, _, _ = launch_config
    team, member = saved_member
    existing = {"id": "codex#3", "owner": "python", "state": "running"}
    registry = Mock()
    registry.read_registry.return_value = [] if concurrent else [existing]
    registry.find_active.return_value = None if concurrent else existing
    registry.claim_external.return_value = existing
    monkeypatch.setattr(workspace, "_host_registry", lambda: registry)
    calls = []

    async def daemon(tool, arguments, _):
        calls.append((tool, arguments))
        if tool == "session_issue":
            return {
                "principal": "codex",
                "session": "codex#4",
                "file": str(credential_path(config.data_dir, "codex#4")),
            }
        assert tool == "session_end"
        return {"session": "codex#4", "ended": True}

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(
            "codex", None, team, "/unused/kiros", config, member_id=member, call=daemon
        )
    assert error.value.code == "session_already_running"
    registry.find_active.assert_called_once_with(
        registry.read_registry.return_value, str(team), member
    )
    if concurrent:
        assert registry.claim_external.call_args.args[0]["id"] == "codex#4"
        assert calls == [
            ("session_issue", {"principal_name": "codex", "agent": "codex"}),
            ("session_end", {"session_id": "codex#4"}),
        ]
    else:
        registry.claim_external.assert_not_called()
        assert calls == []


@pytest.mark.parametrize("registry", [None, object()])
async def test_bound_launch_requires_exclusive_registry(
    launch_config, monkeypatch, registry, saved_member
):
    config, _, _ = launch_config
    monkeypatch.setattr(workspace, "_host_registry", lambda: registry)

    async def daemon(*args):
        pytest.fail("No identity may be issued")

    with pytest.raises(BridgeError, match="exclusive registry"):
        await workspace.prepare(
            "codex",
            None,
            saved_member[0],
            "/unused/kiros",
            config,
            member_id=saved_member[1],
            call=daemon,
        )


async def test_cli_without_principal_shares_no_identity(launch_config, fake_registry, saved_member):
    config, _, _ = launch_config

    async def unexpected(*_):
        pytest.fail("Unlinked CLI launch called the daemon")

    prepared = await workspace.prepare(
        "qwen",
        None,
        saved_member[0],
        "/unused/kiros",
        config,
        member_id=saved_member[1],
        call=unexpected,
    )
    assert prepared["session"] is None and fake_registry.registered == []


@pytest.mark.parametrize(
    "change", ["upper", "lower", "workspace", "member", "origin", "team", "cli"]
)
async def test_exact_debian_launch_origin(launch_config, saved_member, fake_registry, change):
    from contextvars import ContextVar

    config, _, _ = launch_config
    team, member = saved_member
    raw = str(team) if change == "lower" else str(team).upper()
    origin = dict(source="launch", team_id=raw, member_id=member, bridge_team_id="bridge")
    attempt = dict(cli="codex", team_id=raw, member_id=member, origin=origin)
    if change == "workspace":
        attempt["team_id"] = origin["team_id"] = str(uuid4())
    elif change == "member":
        origin["member_id"] = str(uuid4())
    elif change == "origin":
        origin["team_id"] = str(uuid4())
    elif change == "team":
        origin["bridge_team_id"] = "other"
    elif change == "cli":
        attempt["cli"] = "other"
    fake_registry.launch_attempt = ContextVar("attempt", default=attempt)
    calls = []

    async def daemon(tool, arguments, _):
        calls.append(tool)
        if tool == "team_context":
            assert arguments == {"team_id": "bridge"}
            return {}
        assert tool == "session_issue"
        return dict(
            principal="codex",
            session="codex#4",
            file=str(credential_path(config.data_dir, "codex#4")),
        )

    pending = workspace.prepare(
        "codex",
        None,
        team,
        "/unused/kiros",
        config,
        team_id="bridge",
        member_id=member,
        owner="python",
        call=daemon,
    )
    if change in {"upper", "lower"}:
        await pending
        assert calls == ["team_context", "session_issue"]
        (record,) = fake_registry.registered
        assert record["team_id"] == raw and record["member_id"] == member
    else:
        with pytest.raises(BridgeError, match="launch origin mismatch"):
            await pending
        assert calls == ["team_context"]
        assert not fake_registry.registered


def test_claude_subscription_status_is_minimal_and_strict(monkeypatch):
    def status(cmd, **kwargs):
        assert cmd[1:] == ["auth", "status", "--json"]
        assert kwargs["env"]["USER"]
        assert "ANTHROPIC_API_KEY" not in kwargs["env"]
        return Mock(returncode=0, stdout=json.dumps(info).encode())

    info = dict(
        loggedIn=True, authMethod="claude.ai", apiProvider="firstParty", subscriptionType="pro"
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused")
    monkeypatch.setattr(workspace.subprocess, "run", status)
    assert workspace._claude_subscription("/fixture/claude")
    for field, value in [
        ("loggedIn", False),
        ("authMethod", "api_key"),
        ("apiKeySource", "env"),
        ("subscriptionType", None),
    ]:
        previous = info.get(field)
        info[field] = value
        assert not workspace._claude_subscription("/fixture/claude")
        info[field] = previous


async def test_claude_subscription_models_keep_cache_prices_and_recheck_login(
    launch_config, monkeypatch
):
    config, _, _ = launch_config
    model = "claude-sonnet-5-5"
    monkeypatch.setattr(workspace, "_native_model_ids", lambda cli: (model,))
    monkeypatch.setattr(workspace, "_claude_subscription", lambda exe: True)
    prices = [
        dict(component=k, amount=v, unit="1M_tokens", status="official", currency="USD")
        for k, v in [
            ("input", "2"),
            ("output", "10"),
            ("cache_read", "0.1"),
            ("cache_write", "4"),
            ("cache_write", "2.5"),
        ]
    ]
    row = dict(model=model, provider="claude", capabilities=["text"], prices=prices)

    class Reader:
        async def read_provider(self, provider, ids):
            return dict(status="available", models=[row], catalog_revision={"rev": 1})

    assert workspace._catalog_model_price(row) is None
    options = await workspace.member_models("claude", config, reader=Reader(), native_catalog=True)
    assert options["models"] == [model] and options["credential_status"] == "claude_subscription"
    assert options["pricing"][model]["cache_write"] == "4"
    assert options["pricing"][model]["free"] is False
    prices[-1]["status"] = "unknown"
    assert workspace._catalog_model_price(row, claude=True) is None
    monkeypatch.setattr(workspace, "_claude_subscription", lambda exe: False)
    monkeypatch.setattr(
        "kirabridge.agent_manager.tollgate_catalog.TollGateModelCatalogReader",
        lambda settings: Reader(),
    )
    with pytest.raises(BridgeError) as error:
        await workspace.prepare("claude", model, uuid4(), None, config, claude_subscription=True)
    assert error.value.code == "model_invalid"


@pytest.mark.parametrize("owner", ["swift", "python"])
@pytest.mark.parametrize("host", ["server", "unexpected"])
async def test_remote_member_never_prepares_a_local_cli(
    launch_config, fake_registry, monkeypatch, owner, host
):
    config, _, work = launch_config
    team, member = uuid4(), uuid4()
    monkeypatch.setattr(
        workspace, "_saved_model_access", lambda *_: {"id": str(member), "executionHost": host}
    )

    async def unexpected(*args):
        pytest.fail("No identity or team request may be issued")

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(
            "codex",
            None,
            team,
            "/unused/kiros",
            config,
            team_id="demo",
            member_id=str(member),
            owner=owner,
            call=unexpected,
        )
    assert error.value.code == "profile_unavailable"
    assert not work.exists() and not fake_registry.registered
