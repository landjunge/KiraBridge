"""Family launcher contracts for configured CLIs and exact KiraBridge sessions."""

import json
import stat
import sys
import time
import tomllib
from contextvars import ContextVar
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, Mock, call
from uuid import uuid4

import pytest
from test_mcp import http_bridge  # noqa: F401

from kirabridge import kiros_workspace as workspace
from kirabridge.bridge_core.config import AgentConfig, Config, PrincipalConfig
from kirabridge.bridge_core.models import BridgeError
from kirabridge.kiros_terminal_frame import inspect_worker_input
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.session_identity import ENVIRONMENT, credential_path


def test_direct_worker_prompt_uses_existing_codex_readiness_and_echo_proof():
    prompt = "Read and ACK KiraBridge tm-0123456789abcdef0123456789abcdef."
    footer = "\n\n  GPT-6.1-Sol medium · ~\n  ← for agents · ? for shortcuts\n"
    empty = "› Ask Codex to do anything" + footer
    before = {"before": empty, "prompt": prompt}
    assert inspect_worker_input("codex", before)["confirmed"]
    assert inspect_worker_input("codex", {**before, "after": "› " + prompt + footer})["confirmed"]
    assert not inspect_worker_input(
        "codex", {**before, "after": "› " + prompt + " edited" + footer}
    )["confirmed"]
    assert not inspect_worker_input(
        "codex", {**before, "before": "• Working (2s • esc to interrupt)\n\n" + empty}
    )["confirmed"]


@pytest.fixture
def launch_config(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    work = root / "work"
    monkeypatch.setattr(workspace.paths, "work_dir", lambda: work)
    monkeypatch.setattr(workspace.paths, "application_work_dir", lambda app: work / app.lower())
    monkeypatch.setattr(
        workspace.paths, "application_data_dir", lambda app: root / "internal" / app
    )
    read_saved_member = workspace._saved_model_access
    monkeypatch.setattr(
        workspace,
        "_saved_model_access",
        lambda team, member, load=None: read_saved_member(team, member, load) if load else {},
    )
    executable = root / "installed program"
    executable.write_text("#!/bin/sh\nexit 0\n")
    executable.chmod(0o700)
    agents = {}
    for name, kind in (
        ("claude", "claude_code"),
        ("codex", "codex"),
        ("kiros", "kiros"),
        ("qwen", "qwen_acp"),
        ("opencode", "opencode"),
    ):
        configured_path = root / name
        configured_path.symlink_to(executable)
        agents[name] = AgentConfig(kind=kind, executable=str(configured_path), bridge_tools=True)
    config = Config(
        data_dir=str(root / "bridge"),
        principals={
            name: PrincipalConfig() for name in ("local", "claude", "codex", "kiros", "opencode")
        },
        agents=agents,
    )
    config._source_path = str(root / "bridge config.toml")
    return config, executable, work


@pytest.mark.parametrize("cli", ["claude", "codex", "opencode"])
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
    expected_directory = work / "kiros" / str(team)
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
    if cli == "opencode":
        assert not arguments
        native = json.loads(prepared["environment"]["OPENCODE_CONFIG_CONTENT"])
        assert "permission" not in native and native["model"] == model
        server = native["mcp"]["kirabridge"]
        command, *args = server["command"]
        bridge = {"command": command, "args": args, "env": server["environment"]}
    elif cli == "claude":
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
        "directory": str(work / "kiros" / str(team)),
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
        assert identity["session"] == first["session"]
        assert identity["principal"] == "codex"
        assert identity["team_expected_sender_v1"] is True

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

    def read_registry(self):
        return list(self.registered)

    def find_active(self, *args):
        return None

    def claim_external(self, record):
        return self.register_external(record)

    def register_external(self, record):
        self.registered.append(record)
        return record

    def unregister(self, session_id):
        self.unregistered.append(session_id)
        return True


@pytest.fixture
def fake_registry(monkeypatch):
    fake = FakeRegistry()
    monkeypatch.setattr(workspace, "_host_registry", lambda: fake)
    return fake


@pytest.mark.parametrize(
    "receipt",
    [
        {"session": "codex#40", "ended": True},
        {"session": "codex#4", "ended": False},
        {"session": "codex#4", "ended": 1},
        {"session": "codex#4"},
        {"ended": True},
        None,
        TimeoutError(),
    ],
)
async def test_unconfirmed_end_keeps_registration_without_retry(
    launch_config, fake_registry, receipt
):
    config, _, _ = launch_config
    daemon = AsyncMock(side_effect=[receipt])
    with pytest.raises(BridgeError) as error:
        await workspace.end("codex#4", config, call=daemon)
    assert error.value.code == "session_end_unconfirmed"
    daemon.assert_awaited_once_with("session_end", {"session_id": "codex#4"}, config)
    assert fake_registry.unregistered == []


@pytest.mark.parametrize(
    "receipt, confirmed",
    [
        ({"session": "codex#4", "ended": True}, True),
        ({"session": "codex#3", "ended": True}, False),
        ({"session": "codex#4", "ended": False}, False),
        (TimeoutError(), False),
    ],
)
async def test_failed_prepare_cleans_verified_session_once(
    launch_config, fake_registry, monkeypatch, receipt, confirmed
):
    config, _, _ = launch_config
    identity = {
        "principal": "codex",
        "session": "codex#4",
        "file": str(credential_path(config.data_dir, "codex#4")),
    }
    daemon = AsyncMock(side_effect=[identity, receipt])
    monkeypatch.setattr(workspace, "cli_arguments", Mock(side_effect=ValueError("launch failed")))
    with pytest.raises(ValueError if confirmed else BridgeError) as error:
        await workspace.prepare("codex", None, uuid4(), "/unused", config, call=daemon)
    if not confirmed:
        assert error.value.code == "session_end_unconfirmed"
    assert daemon.await_args_list == [
        call("session_issue", {"principal_name": "codex", "agent": "codex"}, config),
        call("session_end", {"session_id": "codex#4"}, config),
    ]
    assert fake_registry.registered[0]["id"] == "codex#4"
    assert fake_registry.unregistered == (["codex#4"] if confirmed else [])


@pytest.mark.parametrize(
    "receipt, expected",
    [
        ({"session": "codex#4", "ended": True}, "session_already_running"),
        ({"session": "codex#3", "ended": True}, "session_end_unconfirmed"),
        ({"session": "codex#4", "ended": False}, "session_end_unconfirmed"),
        (TimeoutError(), "session_end_unconfirmed"),
    ],
)
async def test_managed_claim_lost_releases_only_new_identity_once(
    launch_config, fake_registry, receipt, expected
):
    config, _, _ = launch_config
    attempt = {}
    fake_registry.launch_attempt = ContextVar("launch_attempt", default=None)
    fake_registry.launch_attempt.set(attempt)
    incumbent = {"id": "codex#3", "owner": "swift", "state": "running"}
    fake_registry.find_active = Mock(return_value=None)
    fake_registry.read_registry = Mock(return_value=[])
    fake_registry.claim_external = Mock(return_value=incumbent)
    active = {"codex#3"}
    calls = []

    async def gateway(tool, arguments, _):
        calls.append((tool, arguments))
        if tool == "session_issue":
            attempt.update(issuing=True, issued="codex#4")
            active.add("codex#4")
            return {
                "principal": "codex",
                "session": "codex#4",
                "file": str(credential_path(config.data_dir, "codex#4")),
            }
        assert tool == "session_end"
        if isinstance(receipt, TimeoutError):
            raise receipt
        if receipt == {"session": "codex#4", "ended": True}:
            active.remove(arguments["session_id"])
        return receipt

    with pytest.raises(BridgeError) as error:
        await workspace.prepare(
            "codex",
            None,
            uuid4(),
            "/unused",
            config,
            owner="python",
            member_id=str(uuid4()),
            call=gateway,
        )
    assert error.value.code == expected
    assert calls == [
        ("session_issue", {"principal_name": "codex", "agent": "codex"}),
        ("session_end", {"session_id": "codex#4"}),
    ]
    # KirOS 03db954 would re-reserve and revoke again if the incumbent left
    # before _cancel_start and the attempt were still marked as issuing.
    assert attempt["issuing"] is False
    assert "record" not in attempt
    assert "codex#3" in active
    if expected == "session_already_running":
        assert active == {"codex#3"}
    assert fake_registry.unregistered == []


async def test_managed_own_reservation_leaves_cleanup_to_host(
    launch_config, fake_registry, monkeypatch
):
    config, _, _ = launch_config
    attempt = {"issuing": True, "issued": "codex#4"}
    fake_registry.launch_attempt = ContextVar("launch_attempt", default=None)
    fake_registry.launch_attempt.set(attempt)
    fake_registry.find_active = Mock(return_value=None)
    fake_registry.read_registry = Mock(return_value=[])
    fake_registry.claim_external = lambda record: attempt.setdefault("record", record)
    daemon = AsyncMock(
        return_value={
            "principal": "codex",
            "session": "codex#4",
            "file": str(credential_path(config.data_dir, "codex#4")),
        }
    )
    monkeypatch.setattr(workspace, "cli_arguments", Mock(side_effect=ValueError("launch failed")))
    with pytest.raises(ValueError, match="launch failed"):
        await workspace.prepare(
            "codex",
            None,
            uuid4(),
            "/unused",
            config,
            owner="python",
            member_id=str(uuid4()),
            call=daemon,
        )
    assert attempt["record"]["id"] == "codex#4"
    assert attempt["issuing"] is True
    daemon.assert_awaited_once_with(
        "session_issue", {"principal_name": "codex", "agent": "codex"}, config
    )
    assert fake_registry.unregistered == []


async def test_issue_timeout_never_replays_or_guesses_identity(launch_config, fake_registry):
    config, _, _ = launch_config
    daemon = AsyncMock(side_effect=TimeoutError())
    with pytest.raises(TimeoutError):
        await workspace.prepare("codex", None, uuid4(), "/unused", config, call=daemon)
    daemon.assert_awaited_once_with(
        "session_issue", {"principal_name": "codex", "agent": "codex"}, config
    )
    assert fake_registry.registered == fake_registry.unregistered == []


async def test_prepare_shares_identity_and_end_releases_it(launch_config, fake_registry):
    config, _, _ = launch_config
    team = uuid4()
    member_id = str(uuid4())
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


async def test_prepare_owner_python_is_recorded_for_the_host(launch_config, fake_registry):
    config, _, _ = launch_config
    session = "codex#4"
    session_file = str(credential_path(config.data_dir, session))

    async def daemon(tool, *_):
        assert tool == "session_issue"
        return {"principal": "codex", "session": session, "file": session_file}

    await workspace.prepare(
        "codex",
        None,
        uuid4(),
        "/unused/kiros",
        config,
        member_id=str(uuid4()),
        owner="python",
        call=daemon,
    )
    (record,) = fake_registry.registered
    assert record["owner"] == "python" and record["id"] == session


@pytest.mark.parametrize("concurrent", [False, True])
async def test_prepare_never_launches_a_second_owner(launch_config, monkeypatch, concurrent):
    config, _, _ = launch_config
    team, member = uuid4(), str(uuid4())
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


async def test_linked_member_requires_registry_before_issue(launch_config, monkeypatch):
    config, _, _ = launch_config
    monkeypatch.setattr(workspace, "_host_registry", lambda: None)
    daemon = AsyncMock()
    with pytest.raises(BridgeError, match="exclusive registry"):
        await workspace.prepare(
            "codex", None, uuid4(), "/unused/kiros", config, member_id=str(uuid4()), call=daemon
        )
    daemon.assert_not_awaited()


async def test_cli_without_principal_shares_no_identity(launch_config, fake_registry):
    config, _, _ = launch_config

    async def unexpected(*_):
        pytest.fail("Unlinked CLI launch called the daemon")

    prepared = await workspace.prepare(
        "qwen", None, uuid4(), "/unused/kiros", config, member_id=str(uuid4()), call=unexpected
    )
    assert prepared["session"] is None and fake_registry.registered == []


@pytest.fixture
async def swift_start(launch_config, monkeypatch):
    from threading import Lock

    config, _, _ = launch_config
    team, member = uuid4(), uuid4()
    session = "codex#42"
    rows = []
    lock = Lock()
    registry = Mock()
    registry._registry_lock = lambda: lock
    registry.read_registry = lambda: [row.copy() for row in rows]
    registry.same_workspace_id = lambda a, b: a == b
    registry.find_active.return_value = None

    def claim(record):
        row = dict(
            record, state="starting", started=123.000004, ended=None, pid=None, generation=None
        )
        rows.append(row)
        return row.copy()

    def write(records):
        assert lock.locked()
        rows[:] = records

    registry.claim_external.side_effect = claim
    registry.write_registry.side_effect = write
    monkeypatch.setattr(workspace, "_host_registry", lambda: registry)
    monkeypatch.setattr(workspace.os, "getppid", lambda: 25)
    observed = Mock(
        return_value=dict(pid=42, ppid=25, pgid=42, boot="boot-1234", birth="123.000004")
    )
    monkeypatch.setattr(workspace, "process_generation", observed)
    issue = AsyncMock(
        return_value=dict(
            principal="codex", session=session, file=str(credential_path(config.data_dir, session))
        )
    )
    prepared = await workspace.prepare(
        "codex", None, team, "/unused", config, member_id=str(member), call=issue
    )
    args = (team, member, session, 42, 123000004, prepared["reservation"])
    yield args, rows, observed, registry
    issue.assert_awaited_once()
    registry.claim_external.assert_called_once()
    registry.register_external.assert_not_called()
    registry.unregister.assert_not_called()


def test_swift_started_exact_receipt_once(swift_start, capsys):
    args, rows, _, registry = swift_start
    before = rows[0].copy()
    assert workspace.main(["started", *map(str, args)]) == 0
    assert json.loads(capsys.readouterr().out) == dict(
        confirmed=True,
        team=str(args[0]),
        member=str(args[1]),
        session=args[2],
        pid=42,
        birth=args[4],
        reservation=args[5],
    )
    assert rows == [
        dict(
            before,
            state="running",
            pid=42,
            generation="boot-1234:42:123.000004",
            reserved_at=before["started"],
            started=123.000004,
            owner_confirmed=True,
        )
    ]
    assert workspace.report_start(*args) == {"confirmed": False}
    registry.write_registry.assert_called_once()


@pytest.mark.parametrize("spawn_delay", [0, 5, 6, 8])
@pytest.mark.parametrize("report_delay", [0, 12])
def test_swift_started_uses_kernel_birth_not_reservation_or_report(
    swift_start, monkeypatch, spawn_delay, report_delay
):
    args, rows, observed, _ = swift_start
    reserved = rows[0]["started"]
    birth_us = args[4] + spawn_delay * 1_000_000
    observed.return_value["birth"] = f"{123 + spawn_delay}.000004"
    now = birth_us / 1_000_000 + report_delay
    with monkeypatch.context() as clock:
        clock.setattr(time, "time", lambda: now)
        receipt = workspace.report_start(*args[:4], birth_us, args[5])
    assert receipt["confirmed"] is True
    row = rows[0]
    assert row["started"] == birth_us / 1_000_000
    assert row["reserved_at"] == reserved
    # KirOS compares the record age to the independently observed process age.
    assert now - row["started"] == pytest.approx(report_delay, abs=1e-9)
    assert row["generation"] == f"boot-1234:42:{123 + spawn_delay}.000004"


@pytest.mark.parametrize(
    "change",
    [
        {"owner": "python"},
        {"team_id": str(uuid4())},
        {"member_id": str(uuid4())},
        {"id": "codex#41"},
        {"bridge_session": "codex#43"},
        {"cli": "claude"},
        {"started": 123.6},
        {"state": "ended"},
        {"pid": 42},
        {"generation": "other"},
        "deleted",
        "competitor",
    ],
)
def test_swift_started_never_overwrites_replacement(swift_start, change):
    args, rows, observed, registry = swift_start

    def race(pid):
        if change == "deleted":
            rows.clear()
        elif change == "competitor":
            rows.append(dict(rows[0], id="codex#41", bridge_session="codex#41"))
        else:
            rows[0].update(change)
        return observed.return_value

    observed.side_effect = race
    assert workspace.report_start(*args) == {"confirmed": False}
    registry.write_registry.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [None, {"birth": "123.000005"}, {"boot": "boot-9876"}, {"pid": 43}, {"ppid": 99}, {"pgid": 41}],
)
def test_swift_started_changed_process_consumes_attempt(swift_start, change):
    args, rows, observed, registry = swift_start
    first = observed.return_value
    observed.side_effect = [first, dict(first, **change) if change else None, first]
    assert workspace.report_start(*args) == {"confirmed": False}
    assert rows[0]["state"] == "unconfirmed"
    assert rows[0]["pid"] is rows[0]["generation"] is None
    assert workspace.report_start(*args) == {"confirmed": False}
    registry.write_registry.assert_called_once()


def test_swift_started_requires_native_birth(swift_start):
    args, rows, observed, _ = swift_start
    observed.return_value["birth"] = "123.000005"
    assert workspace.report_start(*args) == {"confirmed": False}
    assert rows[0]["state"] == "unconfirmed"


@pytest.mark.parametrize("change", [None, {"pid": 43}, {"birth": "131.000005"}])
def test_swift_exit_during_publication_withdraws_only_own_evidence(swift_start, change):
    args, rows, observed, registry = swift_start
    reserved = rows[0]["started"]
    args = (*args[:4], 131000004, args[5])
    first = dict(observed.return_value, birth="131.000004")
    observed.side_effect = [first, first, dict(first, **change) if change else None, first]
    assert workspace.report_start(*args) == {"confirmed": False}
    assert rows[0]["state"] == "unconfirmed"
    assert rows[0]["pid"] is rows[0]["generation"] is None
    assert "owner_confirmed" not in rows[0]
    assert rows[0]["started"] == reserved
    assert workspace.report_start(*args) == {"confirmed": False}
    assert registry.write_registry.call_count == 2


def test_swift_changed_readback_never_rewrites(swift_start):
    args, rows, _, registry = swift_start
    registry.write_registry.side_effect = lambda records: rows[0].update(owner="python")
    assert workspace.report_start(*args) == {"confirmed": False}
    assert rows[0]["owner"] == "python"
    registry.write_registry.assert_called_once()


def test_swift_zombie_cannot_confirm_generation(monkeypatch):
    from kirabridge import process_lifecycle

    def zombie(pid, flavor, arg, pointer, size):
        info = pointer._obj
        info.pbi_status = 5
        info.pbi_pid = pid
        info.pbi_start_tvsec = 123
        return size

    lib = Mock()
    lib.proc_pidinfo.side_effect = zombie
    monkeypatch.setattr(process_lifecycle, "_darwin_libs", lambda: (lib, None))
    assert process_lifecycle._darwin_generation(42) is None


@pytest.mark.parametrize("linked", [0, 1, 2])
def test_team_host_sessions_uses_only_the_uniquely_linked_workspace(monkeypatch, linked):
    from types import ModuleType, SimpleNamespace

    module = ModuleType("kiros")
    errors = ModuleType("kiros.errors")
    errors.KirosError = ValueError
    teams = [
        {
            "id": f"workspace-{i}",
            "bridgeTeamID": "rollout",
            "members": [{"id": f"member-{index}", "model": f"model-{index}"} for index in (1, 2)],
        }
        for i in range(linked)
    ]
    snapshot = {
        "selectedTeamID": "workspace-0",
        "teams": [*teams, {"id": "other", "bridgeTeamID": "foreign"}],
    }
    module.host = SimpleNamespace(load=lambda: snapshot)
    profiles = [
        {
            "member_id": f"member-{index}",
            "name": "Same name",
            "cli": "codex",
            "role": "worker",
            "state": "running",
            "reason": None,
            "session": {
                "id": f"codex#{index}",
                "pid": 100 + index,
                "generation": f"generation-{index}",
                "started": 123.0,
                "binding": {"origin": "private"},
            },
        }
        for index in (1, 2)
    ]
    collect = Mock(return_value={"teams": [{"profiles": profiles}], "registry": "ok"})
    module.host_overview = SimpleNamespace(collect=collect)
    monkeypatch.setitem(sys.modules, "kiros", module)
    monkeypatch.setitem(sys.modules, "kiros.errors", errors)

    result = workspace.team_host_sessions("rollout")
    if linked != 1:
        assert result["source_status"] == "unavailable"
        assert result["reason"] == ("kiros_team_ambiguous" if linked else "kiros_team_unlinked")
        collect.assert_not_called()
        return
    collect.assert_called_once_with(snapshot, teams)
    assert result["source_status"] == "observed"
    assert result["workspace_revision"] == workspace.digest(teams[0])
    assert result["workspace_selected"] is True
    assert [row["model"] for row in result["profiles"]] == ["model-1", "model-2"]
    assert [row["session"]["id"] for row in result["profiles"]] == ["codex#1", "codex#2"]
    assert {row["work_state"] for row in result["profiles"]} == {"unknown"}
    assert all("binding" not in row["session"] for row in result["profiles"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cli", "kind", "model", "provider", "catalog_id"),
    [
        ("codex", "codex", "configured-model", "codex", "configured-model"),
        ("claude", "claude_code", "configured-model", "claude", "configured-model"),
        ("opencode", "opencode", "opencode/configured-model", "opencode_zen", "configured-model"),
        ("opencode", "opencode", "opencode-go/configured-model", "opencode_go", "configured-model"),
    ],
)
async def test_team_editor_offers_only_catalog_models_with_exact_cli_routes(
    launch_config, cli, kind, model, provider, catalog_id, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    config, _, _ = launch_config
    config.agents[cli] = AgentConfig(kind=kind, executable="/usr/local/bin/" + cli, model=model)
    prices = [
        {
            "component": component,
            "amount": amount,
            "currency": "USD",
            "unit": "1M_tokens",
            "status": "official",
        }
        for component, amount in (("input", "0.05"), ("output", "0.20"))
    ]
    reader = Mock()
    reader.read_provider = AsyncMock(
        return_value={
            "status": "available",
            "catalog_revision": {"epoch": "catalog", "revision": 4},
            "sync": {"stale_warning": False},
            "models": [
                {
                    "provider": provider,
                    "model": catalog_id,
                    "capabilities": ["text"],
                    "prices": prices,
                },
                {"provider": provider, "model": "unconfigured-model", "capabilities": ["text"]},
            ],
        }
    )
    result = await workspace.member_models(cli, config, reader=reader)
    reader.read_provider.assert_awaited_once_with(provider, [catalog_id])
    assert result == {
        "cli": cli,
        "status": "available",
        "models": [model],
        "credential_status": "unverified",
        "pricing": {model: {"free": False, "input": "0.05", "output": "0.20"}},
    }

    rows = reader.read_provider.return_value["models"]
    rows.append({**rows[0], "prices": []})
    duplicate = await workspace.member_models(cli, config, reader=reader)
    assert duplicate["models"] == [] and "pricing" not in duplicate
    rows.pop()

    prices.clear()
    assert (await workspace.member_models(cli, config, reader=reader))["models"] == []

    reader.read_provider.return_value["sync"]["stale_warning"] = "stale"
    assert (await workspace.member_models(cli, config, reader=reader))["models"] == []
    if provider == "opencode_go":
        reader.read_provider.return_value["sync"]["stale_warning"] = False
        prices.extend(
            [
                {
                    "component": component,
                    "amount": "0",
                    "currency": "USD",
                    "unit": "1M_tokens",
                    "status": "official",
                }
                for component in ("input", "output")
            ]
        )
        for row in reader.read_provider.return_value["models"]:
            row["provider"] = "opencode_zen"
        reader.read_provider.reset_mock()
        selection = await workspace.member_models(cli, config, reader=reader)
        assert selection["models"] == []
        reader.read_provider.assert_awaited_once_with("opencode_go", [catalog_id])


@pytest.mark.asyncio
async def test_team_editor_combines_native_model_evidence_with_tollgate(
    launch_config, tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CODEX_HOME", raising=False)
    native = tmp_path / ".codex"
    native.mkdir()
    model_cache = native / "models_cache.json"
    model_cache.write_text(
        json.dumps(
            {
                "models": [
                    {"slug": "codex-visible", "visibility": "list", "display_name": "GPT-Visible"},
                    {"slug": "codex-hidden", "visibility": "hide", "display_name": "GPT-Hidden"},
                    {
                        "slug": "not-in-tollgate",
                        "visibility": "list",
                        "display_name": "GPT-Unpriced",
                    },
                ]
            }
        )
    )
    config, _, _ = launch_config
    prices = [
        {
            "component": component,
            "amount": "0",
            "currency": "USD",
            "unit": "1M_tokens",
            "status": "official",
        }
        for component in ("input", "output")
    ]
    reader = Mock()
    reader.read_provider = AsyncMock(
        return_value={
            "status": "available",
            "catalog_revision": {"epoch": "catalog", "revision": 4},
            "sync": {"stale_warning": False},
            "models": [
                {"provider": "codex", "model": model, "capabilities": ["text"], "prices": prices}
                for model in ("codex-visible", "codex-hidden", "tollgate-only")
            ],
        }
    )
    result = await workspace.member_models("codex", config, reader=reader)
    reader.read_provider.assert_awaited_once_with("codex", ["codex-visible", "not-in-tollgate"])
    assert result["models"] == ["codex-visible"]
    assert result["native_model_labels"] == {"GPT-Visible": "codex-visible"}

    rows = json.loads(model_cache.read_text())
    rows["models"][2]["display_name"] = "GPT-Visible"
    model_cache.write_text(json.dumps(rows))
    ambiguous = await workspace.member_models("codex", config, reader=reader)
    assert ambiguous["models"] == ["codex-visible"]
    assert "native_model_labels" not in ambiguous

    prices.clear()
    rows["models"][2]["display_name"] = "GPT-Unpriced"
    model_cache.write_text(json.dumps(rows))
    unpriced = await workspace.member_models("codex", config, reader=reader)
    assert "native_model_labels" not in unpriced


def test_native_model_metadata_uses_current_qwen_route_and_explicit_claude_settings(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    qwen = tmp_path / ".qwen"
    qwen.mkdir()
    (qwen / "settings.json").write_text(
        json.dumps(
            {
                "security": {"auth": {"selectedType": "qwen-subscription"}},
                "modelProviders": {
                    "qwen-subscription": [{"id": "qwen-in-use"}],
                    "unused": [{"id": "qwen-other-account"}],
                },
            }
        )
    )
    claude = tmp_path / ".claude"
    claude.mkdir()
    (claude / "settings.json").write_text(
        json.dumps(
            {
                "model": "sonnet",
                "modelSettings": {"claude-explicit-model": {}},
            }
        )
    )
    assert workspace._native_model_ids("qwen") == ("qwen-in-use",)
    assert workspace._native_model_ids("claude") == ("claude-explicit-model",)


@pytest.mark.asyncio
async def test_named_model_choices_use_one_saved_worker_access_and_exact_price(
    launch_config, monkeypatch
):
    from uuid import UUID

    from kirabridge.bridge_core.config import WorkflowControlConfig
    from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL

    config, _, _ = launch_config
    team_id = UUID("8ac4bc59-67d1-4d4d-ab9a-c42067c56b7a")
    member_id = UUID("7073634e-6b9d-4c33-9888-aa5171b69571")
    paid = "deepseek/deepseek-v4.1-flash"
    ref_a, ref_b = ("env:OPENROUTER_API_KEY_" + name for name in ("A", "B"))
    config.agents["kiros"] = AgentConfig(kind="kiros")
    config.agents["routed"] = AgentConfig(
        kind="openrouter_api",
        model=paid,
        api_key_env="OPENROUTER_API_KEY",
        openrouter_fallback_models=[],
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_prompt_bytes=4096,
        openrouter_paid_max_cost_usd=Decimal("0.001"),
        openrouter_credential_routes={
            paid: {"sources": [{"reference": ref_a}]},
            OPENROUTER_DEFAULT_MODEL: {"sources": [{"reference": ref_b}]},
        },
    )
    config.workflow_control = WorkflowControlConfig.model_validate(
        {
            "openrouter_workers": {
                str(member_id): {
                    "workspace_id": str(team_id),
                    "profile": "routed",
                    "project_id": "project",
                    "workflow_id": "job",
                    "consumer_id": "worker",
                    "accounts": {"A": ref_a, "B": ref_b},
                }
            }
        }
    )
    access = {"providerID": "openrouter", "accessID": "A"}
    member = {"id": str(member_id), "cli": "kiros", "accessReference": access}

    async def read(provider, ids):
        assert provider == "openrouter"
        rows = []
        for model in ids:
            prices = ("0.05", "0.20") if model == paid else ("0", "0")
            rows.append(
                {
                    "provider": provider,
                    "model": model,
                    "capabilities": ["text"],
                    "prices": [
                        {
                            "component": component,
                            "amount": amount,
                            "currency": "USD",
                            "unit": "1M_tokens",
                            "status": "official",
                        }
                        for component, amount in zip(("input", "output"), prices, strict=True)
                    ],
                }
            )
        return {
            "status": "available",
            "catalog_revision": {"epoch": "catalog", "revision": 4},
            "sync": {"stale_warning": False},
            "models": rows,
        }

    from kirabridge.agent_manager import tollgate_gate

    balance_reader = Mock(
        side_effect=[
            {"account_id": "A", "status": "observed", "remaining_microusd": 9_000_000},
            {"account_id": "B", "status": "unavailable"},
        ]
    )
    monkeypatch.setattr(tollgate_gate, "read_account_balance", balance_reader)
    reader = Mock(read_provider=AsyncMock(side_effect=read))
    scope = {
        "workspace_id": team_id,
        "member_id": member_id,
        "load_workspace": lambda: {"teams": [{"id": str(team_id), "members": [member]}]},
    }
    denied = await workspace.member_models("kiros", config, reader=reader, **scope)
    assert denied["status"] == "unavailable" and "account_balance" not in denied
    reader.read_provider.assert_not_awaited()
    balance_reader.assert_not_called()
    config.principals["kiros"].agents = ["routed"]
    result = await workspace.member_models("kiros", config, reader=reader, **scope)
    assert result["account_balance"] == {
        "account_id": "A",
        "status": "observed",
        "remaining_microusd": 9_000_000,
    }
    balance_reader.assert_called_once_with(config.workflow_control, "A", ref_a)
    assert result["models"] == [paid]
    assert result["pricing"][paid] == {"free": False, "input": "0.05", "output": "0.20"}
    binding_a = result["access_binding"]
    access["accessID"] = "B"
    result = await workspace.member_models("kiros", config, reader=reader, **scope)
    assert result["account_balance"] == {"account_id": "B", "status": "unavailable"}
    assert result["access_binding"] != binding_a
    balance_reader.assert_called_with(config.workflow_control, "B", ref_b)
    assert result["models"] == [OPENROUTER_DEFAULT_MODEL]
    assert result["pricing"][OPENROUTER_DEFAULT_MODEL]["free"] is True
    assert ref_a not in json.dumps(result) and ref_b not in json.dumps(result)
    access["accessID"] = "foreign"
    assert (await workspace.member_models("kiros", config, reader=reader, **scope))["models"] == []
    for invalid_access in (None, {}, "", {"providerID": "openrouter", "accessID": ["B"]}):
        member["accessReference"] = invalid_access
        refused = await workspace.member_models("kiros", config, reader=reader, **scope)
        assert refused["status"] == "unavailable"
        assert refused["models"] == [] and "account_balance" not in refused
    assert reader.read_provider.await_count == balance_reader.call_count == 2

    member["accessReference"] = {"providerID": "openrouter", "accessID": "A"}
    balance_reader.side_effect = None
    balance_reader.return_value = {"account_id": "A", "status": "observed"}

    async def read_after_switch(provider, ids):
        member["accessReference"] = {"providerID": "openrouter", "accessID": "B"}
        return await read(provider, ids)

    reader.read_provider.side_effect = read_after_switch
    changed = await workspace.member_models("kiros", config, reader=reader, **scope)
    assert changed["status"] == "unavailable"
    assert changed["models"] == [] and "account_balance" not in changed

    member["accessReference"] = {"providerID": "openrouter", "accessID": "A"}
    reader.read_provider.reset_mock()

    def revoked_balance(*_args):
        config.principals["kiros"].agents = []
        return {"account_id": "A", "status": "observed"}

    balance_reader.side_effect = revoked_balance
    revoked = await workspace.member_models("kiros", config, reader=reader, **scope)
    assert revoked["status"] == "unavailable"
    assert revoked["models"] == [] and "account_balance" not in revoked
    reader.read_provider.assert_not_awaited()


async def test_named_kiros_model_launch_binds_the_exact_api_profile(launch_config, monkeypatch):
    from kirabridge.bridge_core.config import OpenRouterWorkerBudget

    config, executable, _ = launch_config
    team, member = uuid4(), uuid4()
    model = "deepseek/deepseek-v4.1-flash"
    ref = "env:OPENROUTER_API_KEY_NAMED"
    config.agents["named"] = AgentConfig(
        kind="openrouter_api",
        model=model,
        openrouter_fallback_models=[],
        openrouter_credential_routes={model: {"sources": [{"reference": ref}]}},
        openrouter_allow_paid=True,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_prompt_bytes=4096,
        openrouter_paid_max_cost_usd=Decimal("0.001"),
    )
    config.workflow_control.openrouter_workers[member] = OpenRouterWorkerBudget(
        workspace_id=team,
        profile="named",
        project_id="project",
        workflow_id="existing",
        consumer_id="worker-budget",
        accounts={"B": ref},
    )
    config.principals["kiros"].agents = ["kiros", "named"]
    saved = {
        "cli": "kiros",
        "model": model,
        "accessReference": {"providerID": "openrouter", "accessID": "B"},
    }
    reader = Mock(return_value=saved)
    monkeypatch.setattr(workspace, "_saved_model_access", reader)
    monkeypatch.setattr(workspace, "_host_registry", lambda: FakeRegistry())
    session_id = "kiros#7"
    session_file = str(credential_path(config.data_dir, session_id))
    daemon = AsyncMock(
        return_value={"principal": "kiros", "session": session_id, "file": session_file}
    )

    result = await workspace.prepare(
        "kiros",
        model,
        team,
        str(executable),
        config,
        member_id=str(member),
        call=daemon,
    )
    reader.assert_called_once_with(team, member)
    assert result["arguments"] == [
        "--model",
        model,
        "--session-file",
        session_file,
        "--api",
        "named",
    ]
    assert ref not in repr(result)
    daemon.assert_awaited_once()

    saved["accessReference"]["accessID"] = "A"
    daemon.reset_mock()
    with pytest.raises(BridgeError, match="model and access could not be confirmed"):
        await workspace.prepare(
            "kiros",
            model,
            team,
            str(executable),
            config,
            member_id=str(member),
            call=daemon,
        )
    daemon.assert_not_awaited()


def test_paid_openrouter_bound_is_loadable_in_operator_configuration(tmp_path):
    from kirabridge.bridge_core.config import load_config
    from kirabridge.bridge_core.models import digest

    path = tmp_path / "bridge.toml"
    path.write_text("""
[agents.named]
kind = "openrouter_api"
model = "deepseek/deepseek-v4.1-flash"
openrouter_allow_paid = true
openrouter_fallback_models = []
openrouter_paid_max_output_tokens = 16
openrouter_paid_max_prompt_bytes = 4096
openrouter_paid_max_cost_usd = "0.001"
""")
    config = load_config(str(path))
    assert config.agents["named"].openrouter_paid_max_cost_usd == Decimal("0.001")
    assert config._effective_sha256 == digest(config.model_dump(mode="json"))
    assert load_config(str(path))._effective_sha256 == config._effective_sha256


async def test_live_opencode_picker_requires_exact_zen_prices(launch_config):
    config, _, _ = launch_config
    config.agents["opencode"].model = "opencode/big-pickle"
    team, member = uuid4(), uuid4()
    native_member = {"id": str(member), "cli": "opencode", "model": "opencode/big-pickle"}
    reader = Mock()

    def model_row(model, price, provider="opencode_zen"):
        return {
            "provider": provider,
            "model": model,
            "capabilities": ["text"],
            "prices": [
                {
                    "component": component,
                    "amount": price,
                    "currency": "USD",
                    "unit": "1M_tokens",
                    "status": "official",
                }
                for component in ("input", "output")
            ],
        }

    reader.read_provider = AsyncMock(
        return_value={
            "status": "available",
            "catalog_revision": {"epoch": "catalog", "revision": 4},
            "models": [
                model_row("big-pickle", "0"),
                model_row("minimax-m2.5-free", "0.01"),
                model_row("nemotron-3-super-free", "0", "opencode_go"),
            ],
        }
    )
    options = {
        "reader": reader,
        "workspace_id": team,
        "member_id": member,
        "live_picker": True,
        "load_workspace": lambda: {"teams": [{"id": str(team), "members": [native_member]}]},
    }
    zen = await workspace.member_models("opencode", config, **options)
    reader.read_provider.assert_awaited_once_with(
        "opencode_zen",
        ["big-pickle", "minimax-m2.5-free", "nemotron-3-super-free"],
    )
    assert zen["native_model_labels"] == {"Big Pickle": "opencode/big-pickle"}
    assert zen["models"] == ["opencode/big-pickle"]

    config.agents["opencode"].model = "opencode-go/big-pickle"
    native_member["model"] = "opencode-go/big-pickle"
    reader.reset_mock()
    assert (await workspace.member_models("opencode", config, **options))["models"] == []
    reader.read_provider.assert_not_awaited()


async def test_opencode_launch_keeps_model_state_per_member(launch_config, monkeypatch):
    config, _, work = launch_config
    monkeypatch.setattr(workspace, "_host_registry", lambda: FakeRegistry())
    team, first, second = uuid4(), uuid4(), uuid4()
    session = "opencode#7"
    ticket = AsyncMock(
        return_value={
            "principal": "opencode",
            "session": session,
            "file": str(credential_path(config.data_dir, session)),
        }
    )

    async def state(member):
        prepared = await workspace.prepare(
            "opencode",
            "opencode/big-pickle",
            team,
            "/unused",
            config,
            member_id=str(member),
            call=ticket,
        )
        return Path(prepared["environment"]["XDG_STATE_HOME"])

    state_a = await state(first)
    state_b = await state(second)
    expected = (
        work.parent / "internal" / "KirOS" / "opencode-state" / str(team)
        if sys.platform == "darwin"
        else work / "kiros" / str(team) / "opencode-state"
    )
    assert state_a == expected / str(first)
    assert state_b == expected / str(second)
    assert (await state(first)) == state_a
    assert state_a.is_dir() and state_b.is_dir()
    if sys.platform != "win32":
        assert stat.S_IMODE(state_a.stat().st_mode) == 0o700
        assert stat.S_IMODE(state_b.stat().st_mode) == 0o700


def test_claude_picker_labels_require_exact_priced_unambiguous_versions():
    expected = "claude-sonnet-5-5"
    dated = "claude-sonnet-5-5-20261214"
    assert workspace._claude_priced_labels(
        [expected, "sonnet", "claude-haiku-5-5"],
        {expected},
    ) == {"Sonnet 5.5": expected}
    assert workspace._claude_priced_labels([dated], {dated}) == {}
    assert workspace._claude_priced_labels([expected, dated], {expected}) == {}


@pytest.mark.parametrize("cli", ["kiros", "claude", "codex", "opencode"])
async def test_named_access_without_launch_binding_denies_before_any_effect(
    launch_config,
    monkeypatch,
    cli,
):
    config, executable, work = launch_config
    team, member = uuid4(), uuid4()
    monkeypatch.setattr(
        workspace,
        "_saved_model_access",
        Mock(
            return_value={
                "cli": cli,
                "accessReference": {"providerID": "openrouter", "accessID": "B"},
            }
        ),
    )
    daemon = AsyncMock()
    with pytest.raises(BridgeError) as error:
        await workspace.prepare(
            cli,
            None,
            team,
            str(executable),
            config,
            member_id=str(member),
            call=daemon,
        )
    assert error.value.code == "model_invalid"
    daemon.assert_not_awaited()
    assert not work.exists()


async def test_chatgpt_catalog_is_native_and_requires_confirmed_login(launch_config, monkeypatch):
    config, executable, _ = launch_config
    monkeypatch.setattr(
        workspace, "_codex_native_models", lambda: [{"slug": "native", "display_name": "GPT-Test"}]
    )
    prices = [
        {
            "component": key,
            "amount": "0.02",
            "unit": "1M_tokens",
            "currency": "USD",
            "status": "official",
        }
        for key in ("input", "output", "cache_read")
    ]
    row = {"provider": "codex", "model": "native", "capabilities": ["text"], "prices": prices}
    reader = Mock()
    reader.read_provider = AsyncMock(
        return_value={"status": "available", "catalog_revision": "v1", "models": [row]}
    )
    assert not (await workspace.member_models("codex", config, reader=reader))["models"]

    async def read():
        return await workspace.member_models("codex", config, reader=reader, native_catalog=True)

    assert (await read())["credential_status"] == "chatgpt_login_required"
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-inherit")
    executable.write_text(
        '#!/bin/sh\n[ -z "$OPENAI_API_KEY" ] && [ "$*" = "login status" ] && '
        'echo "Logged in using ChatGPT" >&2\n'
    )
    observed = await read()
    assert observed["models"] == ["native"]
    assert observed["credential_status"] == "chatgpt_login"
    assert observed["pricing"]["native"]["cache_read"] == "0.02"
    assert observed["pricing"]["native"]["free"] is False
    prices[-1]["status"] = "unknown"
    assert not (await read())["models"]


async def test_chatgpt_recheck_before_issue(launch_config, monkeypatch):
    config, _, _ = launch_config
    choices = {"models": ["native"], "credential_status": "unverified"}
    monkeypatch.setattr(workspace, "member_models", AsyncMock(return_value=choices))
    issue = AsyncMock(
        return_value={
            "principal": "codex",
            "session": "codex#3",
            "file": str(credential_path(config.data_dir, "codex#3")),
        }
    )

    async def prepare():
        return await workspace.prepare(
            "codex", "native", uuid4(), "/unused", config, chatgpt_login=True, call=issue
        )

    with pytest.raises(workspace.BridgeError):
        await prepare()
    issue.assert_not_awaited()
    choices["credential_status"] = "chatgpt_login"
    result = await prepare()
    assert result["arguments"][-4:] == [
        "-c",
        'forced_login_method="chatgpt"',
        "-c",
        'model_provider="openai"',
    ]


@pytest.mark.parametrize(
    "field", ["team_id", "member_id", "owner", "bridge_session", "state", "cli"]
)
def test_claim_must_confirm_exact_linked_member(field):
    record = dict(id="codex#9", owner="swift", cli="codex", team_id="team",
                  member_id="member", bridge_session="codex#9", state="running")
    with pytest.raises(BridgeError, match="registration mismatch"):
        workspace._register_session(object(), record, lambda row: {**row, field: "other"})
