"""A newly returned TTY is not authority to choose an arbitrary native view."""

import asyncio
import sys
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest
from kirabridge.session_manager import CardLaunchProfile, SessionManager, SessionOpen
from kirabridge.session_ports import SessionPorts


def manager_for_open(tmp_path, rows):
    policy = SimpleNamespace(
        roots=[str(tmp_path)],
        terminal_roots=[str(tmp_path)],
        executables=[sys.executable],
        agents=[],
        allow_any_executable=False,
    )
    authorization = SimpleNamespace(
        principal=Mock(return_value=policy),
        validate_window=Mock(),
        check_window=Mock(),
        window_outcome=Mock(),
    )
    native = SimpleNamespace(
        desktop=object(),
        open=AsyncMock(return_value={"tty": "/dev/ttys004", "opened": True, "window_id": 123}),
        catalog=AsyncMock(return_value=deepcopy(rows)),
        process_identity=AsyncMock(return_value="501 ttys004 Sun Nov 1 12:00:00 2026 344 /bin/zsh"),
        process_working_directory=AsyncMock(return_value=str(tmp_path)),
        verify_opened=AsyncMock(),
        send_confirmed=AsyncMock(),
    )
    ports = SessionPorts(
        authorization=authorization,
        input_release=None,
        audit=None,
        environment={"PATH": "/usr/bin:/bin"},
        agent_registry=lambda: ({}, {}),
        clipboard_lock=asyncio.Lock(),
        visible_required=lambda _: True,
    )
    manager = SessionManager(ports, terminal_app=native)
    manager.read = AsyncMock(return_value={"text": "KiraBridge visible % "})
    return manager, native, authorization


def row(window=123, pid=345, **extra):
    return {
        "pane_id": f"terminal:{window}:ttys004",
        "expected_pid": pid,
        "tty": "/dev/ttys004",
        "busy": False,
        **extra,
    }


@pytest.mark.parametrize(
    "rows",
    [
        [row(), row(window=124)],
        [row(identity_ambiguous=True)],
    ],
)
@pytest.mark.parametrize("with_command", [False, True])
async def test_new_window_cannot_adopt_ambiguous_tty_view(
    tmp_path, rows, with_command, native_session_platform
):
    manager, native, authorization = manager_for_open(tmp_path, rows)
    args = SessionOpen(cwd=str(tmp_path), argv=[sys.executable] if with_command else [])

    with pytest.raises(BridgeError) as error:
        await manager.open("chatgpt", args, task_id="new-window")

    assert error.value.code == "visible_target_ambiguous"
    native.open.assert_awaited_once()
    native.catalog.assert_awaited_once()
    native.send_confirmed.assert_not_awaited()
    native.process_identity.assert_not_awaited()
    manager.read.assert_not_awaited()
    authorization.window_outcome.assert_called_once_with("chatgpt", "new-window", "opened")


async def test_unique_new_window_keeps_exact_handle_and_command(tmp_path, native_session_platform):
    selected = row()
    manager, native, authorization = manager_for_open(tmp_path, [selected])
    args = SessionOpen(cwd=str(tmp_path), argv=[sys.executable])

    result = await manager.open("chatgpt", args, task_id="new-window")

    assert result["pane_id"] == selected["pane_id"]
    assert result["expected_pid"] == selected["expected_pid"]
    assert result["opened"] is True
    native.open.assert_awaited_once()
    native.send_confirmed.assert_awaited_once()
    assert native.send_confirmed.await_args.args[0] == selected
    authorization.window_outcome.assert_called_once_with("chatgpt", "new-window", "opened")


def controlled_open(tmp_path):
    selected = row(
        window_id=123, visual_window_id=456, process_owner_verified=True, controlled_shell=True
    )
    manager, native, authorization = manager_for_open(tmp_path, [selected])
    receipt = {
        "tty": selected["tty"],
        "window_id": 123,
        "opened": True,
        "creation_bound": True,
        "separate_window": True,
        "tagged": True,
        "physical_window": {"cg_window_id": 456},
    }
    native.open.return_value = receipt
    token = {"generation": "new-shell", "zdotdir": str(tmp_path), "tag": "controlled-shell"}
    manager.zle_readiness = SimpleNamespace(
        create=AsyncMock(return_value=token), bind=AsyncMock(), close_session=AsyncMock()
    )
    timeout = BridgeError("session_observation_timeout", "Read-only process observation timed out")
    timeout.provider_error = {"phase": "native_process_catalog", "reason": "timeout"}
    return manager, native, authorization, selected, receipt, token, timeout


@pytest.mark.parametrize("terminal_timeout", [False, True])
async def test_controlled_open_recovers_from_one_read_only_timeout(
    tmp_path, native_session_platform, terminal_timeout
):
    manager, native, authorization, selected, receipt, token, timeout = controlled_open(tmp_path)
    if terminal_timeout:
        timeout = BridgeError("session_transport_unavailable", "Terminal read timed out")
        timeout.provider_error = {"phase": "native_terminal_read", "reason": "timeout"}
    native.catalog.side_effect = [timeout, [selected]]
    on_created = AsyncMock()

    result = await manager.open(
        "chatgpt",
        SessionOpen(cwd=str(tmp_path), controlled_shell=True),
        task_id="new-window",
        on_created=on_created,
    )

    assert result["pane_id"] == selected["pane_id"]
    assert result["expected_pid"] == selected["expected_pid"]
    assert result["creation_receipt"] == receipt
    assert result["lifecycle"]["command"] == "not_requested"
    assert native.catalog.await_count == 2
    native.open.assert_awaited_once()
    native.send_confirmed.assert_not_awaited()
    manager.zle_readiness.bind.assert_awaited_once_with(token, selected)
    authorization.window_outcome.assert_called_once_with("chatgpt", "new-window", "opened")


@pytest.mark.parametrize(
    ("failure", "expected_code", "catalog_observations"),
    [
        ("second_timeout", "session_observation_timeout", 2),
        ("replaced_window", "visible_target_changed", 2),
        ("unverified_owner", "visible_target_changed", 2),
        ("unproved_creation", "session_observation_timeout", 1),
        ("incomplete_catalog", "session_catalog_incomplete", 1),
    ],
)
async def test_controlled_open_recovery_preserves_readback_gates(
    tmp_path, native_session_platform, failure, expected_code, catalog_observations
):
    manager, native, authorization, selected, receipt, _, timeout = controlled_open(tmp_path)
    if failure == "unproved_creation":
        receipt["tagged"] = False
    if failure == "incomplete_catalog":
        native.catalog.side_effect = BridgeError("session_catalog_incomplete", "Incomplete read")
    elif failure == "second_timeout":
        native.catalog.side_effect = [timeout, timeout]
    else:
        if failure == "replaced_window":
            selected["visual_window_id"] = 789
        if failure == "unverified_owner":
            selected["process_owner_verified"] = False
        native.catalog.side_effect = [timeout, [selected]]

    with pytest.raises(UncertainExecution) as error:
        await manager.open(
            "chatgpt", SessionOpen(cwd=str(tmp_path), controlled_shell=True), task_id="new-window"
        )

    assert error.value.code == expected_code
    assert error.value.provider_error["creation_receipt"] == receipt
    assert error.value.provider_error["command_submission"] == "not_requested"
    assert error.value.provider_error["automatic_retry"] is False
    assert native.catalog.await_count == catalog_observations
    native.open.assert_awaited_once()
    native.send_confirmed.assert_not_awaited()
    manager.zle_readiness.bind.assert_not_awaited()
    authorization.window_outcome.assert_called_once_with("chatgpt", "new-window", "opened")


async def test_interactive_agent_start_reports_bound_process_lifecycle(
    tmp_path, native_session_platform
):
    shell = row()
    agent = {
        **shell,
        "processes": [{"pid": 901, "ppid": shell["expected_pid"], "name": "codex"}],
    }
    manager, native, _ = manager_for_open(tmp_path, [shell])
    native.catalog = AsyncMock(side_effect=[[shell], [agent]])
    native.read = AsyncMock(return_value={"text": "Codex composer"})
    profile = SimpleNamespace(executable=sys.executable)
    binding = AsyncMock(return_value={"state": "bound"})
    manager.ports = replace(
        manager.ports,
        agent_registry=lambda: ({"codex": profile}, {}),
        agent_started=binding,
    )
    manager.agent_registry = manager.ports.agent_registry

    result = await manager.open(
        "chatgpt",
        SessionOpen(cwd=str(tmp_path), argv=[sys.executable]),
        task_id="codex-start",
    )

    assert result["lifecycle"] == {
        "window": "confirmed",
        "command": "submitted",
        "agent_process": "started",
        "agent_pid": 901,
        "binding": "bound",
        "input_readiness": "unknown",
    }
    binding.assert_awaited_once_with("chatgpt", "codex", {**agent, "agent_pid": 901})
    native.send_confirmed.assert_awaited_once()


async def test_selected_share_observes_exact_executable_without_binding_other_profile(
    tmp_path, native_session_platform
):
    shell = row()
    executable = str(Path(sys.executable).resolve())
    agent = {
        **shell,
        "processes": [
            {"pid": 901, "ppid": shell["expected_pid"], "name": "claude", "image": executable}
        ],
    }
    manager, native, _ = manager_for_open(tmp_path, [shell])
    native.catalog = AsyncMock(side_effect=[[shell], [agent]])
    native.process_identity.side_effect = [
        "501 ttys004 Sun Nov 1 12:00:00 2026 344 /bin/zsh",
        f"501 ttys004 Sun Nov 1 12:01:00 2026 {shell['expected_pid']} {executable}",
    ]
    chosen = AgentConfig(kind="claude_code", executable=sys.executable, model="work")
    manager.agent_registry = lambda: ({"claude": chosen, "local": chosen}, {})
    binding = AsyncMock()
    manager.ports = replace(manager.ports, agent_started=binding)
    args = SessionOpen(
        cwd=str(tmp_path),
        argv=[sys.executable, "--model", "work"],
        window_authorization="mock-verified-grant",
        launch_profile=CardLaunchProfile(
            id="local", executable=executable, profile_sha256=digest(chosen.model_dump(mode="json"))
        ),
    )
    result = await manager.open("local", args, task_id="control-selected")
    assert result["lifecycle"]["launch_profile"] == "local"
    assert result["lifecycle"]["agent_pid"] == 901
    assert result["lifecycle"]["binding"] == "unbound"
    assert result["lifecycle"]["input_readiness"] == "unknown"
    native.process_identity.assert_any_await(901, detailed=True)
    native.send_confirmed.assert_awaited_once()
    binding.assert_not_awaited()


async def test_direct_shared_executable_rejects_before_open(tmp_path, native_session_platform):
    manager, native, _ = manager_for_open(tmp_path, [])
    chosen = AgentConfig(kind="claude_code", executable=sys.executable)
    manager.agent_registry = lambda: ({"claude": chosen, "local": chosen}, {})
    args = SessionOpen(cwd=str(tmp_path), argv=[sys.executable])
    with pytest.raises(BridgeError) as error:
        await manager.open("local", args, task_id="direct-ambiguous")
    assert error.value.code == "visible_target_ambiguous"
    native.open.assert_not_awaited()


@pytest.mark.parametrize("mismatch", ["absent", "config", "executable"])
async def test_selected_profile_mismatch_cannot_open_window(
    tmp_path, native_session_platform, mismatch
):
    manager, native, _ = manager_for_open(tmp_path, [])
    chosen = AgentConfig(kind="claude_code", executable=sys.executable, model="work")
    manager.agent_registry = lambda: ({"local": chosen}, {})
    args = SessionOpen(
        cwd=str(tmp_path),
        argv=[sys.executable, "--model", "work"],
        window_authorization="mock-verified-grant",
        launch_profile=CardLaunchProfile(
            id="missing" if mismatch == "absent" else "local",
            executable="/bin/echo"
            if mismatch == "executable"
            else str(Path(sys.executable).resolve()),
            profile_sha256="a" * 64
            if mismatch == "config"
            else digest(chosen.model_dump(mode="json")),
        ),
    )
    with pytest.raises(BridgeError) as error:
        await manager.open("local", args, task_id="control-mismatch")
    assert error.value.code == "visible_target_changed"
    native.open.assert_not_awaited()


async def test_selected_profile_will_not_confirm_same_name_on_a_different_image(
    tmp_path, native_session_platform
):
    expected = Path(sys.executable).resolve()
    selected = row(
        processes=[
            {"pid": 901, "ppid": 345, "name": "claude", "image": str(tmp_path / expected.name)}
        ]
    )
    manager, native, _ = manager_for_open(tmp_path, [selected])
    observed, process = await manager._confirm_started_agent(
        "/dev/ttys004",
        "claude",
        selected["pane_id"],
        345,
        set(),
        time.monotonic() + 0.02,
        executable=str(expected),
    )
    assert observed is None and process is None
    native.process_identity.assert_not_awaited()


async def test_started_agent_only_matches_the_launch_executable(tmp_path, native_session_platform):
    manager, _, _ = manager_for_open(tmp_path, [])
    profile = SimpleNamespace(executable=sys.executable)
    manager.ports = replace(
        manager.ports,
        agent_registry=lambda: ({"codex": profile}, {}),
    )
    manager.agent_registry = manager.ports.agent_registry

    # The executable as a data argument (not argv[0]) must never start a CLI.
    assert manager._started_agent(["/bin/cat", sys.executable]) is None
    assert manager._started_agent([]) is None
    # The actual launch position is argv[0].
    assert manager._started_agent([sys.executable, "--some-arg"]) == "codex"


async def test_started_process_cannot_be_adopted_after_tty_identity_changes(
    tmp_path, native_session_platform
):
    manager, native, _ = manager_for_open(tmp_path, [])
    replacement = {
        **row(window=124, pid=346),
        "processes": [{"pid": 901, "ppid": 346, "name": "codex"}],
    }
    native.catalog = AsyncMock(return_value=[replacement])

    with pytest.raises(BridgeError) as error:
        await manager._confirm_started_agent(
            "/dev/ttys004",
            "codex",
            "terminal:123:ttys004",
            345,
            set(),
            time.monotonic() + 1,
        )

    assert error.value.code == "visible_target_changed"


async def test_started_process_catalog_timeout_remains_unknown(tmp_path, native_session_platform):
    manager, native, _ = manager_for_open(tmp_path, [])
    native.catalog = AsyncMock(side_effect=asyncio.Event().wait)

    started, process = await manager._confirm_started_agent(
        "/dev/ttys004",
        "codex",
        "terminal:123:ttys004",
        345,
        set(),
        time.monotonic() + 0.01,
    )

    assert started is None and process is None


async def test_interactive_agent_start_unknown_process_is_not_replayed(
    tmp_path, native_session_platform
):
    shell = row()
    manager, native, _ = manager_for_open(tmp_path, [shell])
    native.catalog = AsyncMock(return_value=[shell])
    native.read = AsyncMock(return_value={"text": "KiraBridge visible % "})
    manager.ports = replace(
        manager.ports,
        agent_registry=lambda: ({"codex": SimpleNamespace(executable=sys.executable)}, {}),
    )
    manager.agent_registry = manager.ports.agent_registry
    binding = AsyncMock()
    manager.ports = replace(manager.ports, agent_started=binding)
    manager._confirm_started_agent = AsyncMock(return_value=(None, None))
    with pytest.raises(UncertainExecution) as error:
        await manager.open(
            "chatgpt",
            SessionOpen(cwd=str(tmp_path), argv=[sys.executable]),
            task_id="codex-start-unknown",
        )

    assert getattr(error.value, "code", None) == "session_open_pending"
    assert error.value.provider_error["start_evidence"]["command_submitted"] is True
    assert error.value.provider_error["start_evidence"]["automatic_retry"] is False
    native.send_confirmed.assert_awaited_once()
    binding.assert_not_awaited()


@pytest.mark.parametrize("stable", [True, False])
async def test_owned_launch_keeps_receipt_when_generation_is_unstable(
    tmp_path, native_session_platform, monkeypatch, stable
):
    shell = row()
    agent = {"pid": 901, "ppid": 345, "name": "codex"}
    launched = row(processes=[agent], agent_pid=901)
    manager, native, _ = manager_for_open(tmp_path, [shell])
    native.catalog = AsyncMock(side_effect=[[shell], [launched]])
    manager.agent_registry = lambda: (
        {"codex": AgentConfig(kind="codex", executable=sys.executable)},
        {},
    )
    manager._confirm_started_agent = AsyncMock(return_value=(launched, agent))
    before = {pid: {"boot": "boot-fixture", "pid": pid, "birth": str(pid)} for pid in (345, 901)}
    after = before if stable else {**before, 901: {**before[901], "birth": "1000"}}
    monkeypatch.setattr(
        "kirabridge.session_manager.fresh_generations", Mock(side_effect=[before, after])
    )
    receipt = Mock()

    result = await manager.open(
        "local",
        SessionOpen(cwd=str(tmp_path), argv=[sys.executable]),
        task_id="control-owned-launch",
        on_agent_observed=receipt,
    )
    assert result["lifecycle"]["agent_process"] == "started"
    native.send_confirmed.assert_awaited_once()
    if stable:
        receipt.assert_called_once_with("codex", before[901])
    else:
        receipt.assert_not_called()


@pytest.mark.parametrize(
    "wrong,created", [(row(window=124), 123), (row(window_id=124), 123), (row(), None)]
)
async def test_first_catalog_must_match_created_window(
    tmp_path, native_session_platform, wrong, created
):
    manager, native, _ = manager_for_open(tmp_path, [wrong])
    native.open.return_value.update(window_id=created)
    with pytest.raises(UncertainExecution) as error:
        await manager.open("local", SessionOpen(cwd=str(tmp_path), argv=[sys.executable]))
    assert error.value.code == "visible_target_changed"
    native.send_confirmed.assert_not_awaited()
    manager.read.assert_not_awaited()


@pytest.mark.parametrize("change", ["reordered", "closed", "pid", "reused-tty", "cwd"])
async def test_existing_tab_open_tracks_external_changes_without_fallback(
    tmp_path, native_session_platform, monkeypatch, change
):
    parent = dict(
        row(window=111, pid=777), pane_id="terminal:111:ttys003", tty="/dev/ttys003", window_id=111
    )
    child = row(window_id=123)
    manager, native, authorization = manager_for_open(tmp_path, [parent])
    args = SessionOpen(
        cwd=str(tmp_path), tab_of={"pane_id": parent["pane_id"], "expected_pid": 777}
    )
    initial = (
        [] if change == "closed" else [{**parent, "expected_pid": 778 if change == "pid" else 777}]
    )
    new_rows = [{**child, "tab_index": 3}, parent]
    if change == "reused-tty":
        new_rows[0].update(window_id=555, pane_id="terminal:555:ttys004")
    if change == "cwd":
        native.process_working_directory.return_value = "/another"
    native.available = True
    native.catalog.side_effect = [initial, new_rows]
    opened = AsyncMock(
        return_value={"window_id": 123, "tty": child["tty"], "separate_window": False}
    )
    monkeypatch.setattr("kirabridge.platform_adapters.macos.terminal_tab.open_tab", opened)
    if change == "reordered":
        result = await manager.open("chatgpt", args, task_id="new-tab")
        assert result["pane_id"] == child["pane_id"] and result["expected_pid"] == 345
        assert not result["separate_window"]
    else:
        with pytest.raises(BridgeError):
            await manager.open("chatgpt", args, task_id="new-tab")
    assert opened.await_count == int(change not in {"closed", "pid"})
    native.open.assert_not_awaited()
    native.send_confirmed.assert_not_awaited()


async def test_tab_argv_only_runs_in_confirmed_child(
    tmp_path, native_session_platform, monkeypatch
):
    parent = dict(
        row(window=111, pid=777), pane_id="terminal:111:ttys003", tty="/dev/ttys003", window_id=111
    )
    child = row(window_id=123)
    manager, native, _ = manager_for_open(tmp_path, [parent])
    native.available = True
    native.catalog.side_effect = [[parent], [parent, child]]
    receipt = {**child, "tab_of": parent["pane_id"], "separate_window": False}
    opened = AsyncMock(return_value=receipt)
    monkeypatch.setattr("kirabridge.platform_adapters.macos.terminal_tab.open_tab", opened)
    args = SessionOpen(
        cwd=str(tmp_path),
        tab_of={"pane_id": parent["pane_id"], "expected_pid": 777},
        argv=[sys.executable, "a b"],
    )
    result = await manager.open("chatgpt", args, task_id="tab-agent")
    assert result["pane_id"] == child["pane_id"]
    native.send_confirmed.assert_awaited_once()
    call = native.send_confirmed.await_args
    assert call.args[0] == child and call.args[1].endswith("'a b'")
    assert call.kwargs["tab_receipt"] == receipt and call.kwargs["require_physical_visibility"]
    native.open.assert_not_awaited()


@pytest.mark.parametrize(
    "change", ["identical", "model", "kind", "third", "only_local", "only_claude", "window"]
)
async def test_claude_tab_alias_resolves_only_for_identical_authorized_profiles(
    tmp_path, native_session_platform, monkeypatch, change
):
    executable = tmp_path / "claude"
    executable.symlink_to(sys.executable)
    profile = AgentConfig(kind="claude_code", executable=str(executable))
    profiles = {"local": profile.model_copy(), "claude": profile}
    if change == "model":
        profiles["local"].model = "other"
    elif change == "kind":
        profiles["local"].kind = "codex"
    elif change == "third":
        profiles["third"] = profile.model_copy()
    parent = dict(
        row(window=111, pid=777), pane_id="terminal:111:ttys003", tty="/dev/ttys003", window_id=111
    )
    child = row(window_id=123)
    process = {"pid": 901, "ppid": 345, "name": "claude", "image": str(executable)}
    started = {**child, "processes": [process]}
    manager, native, auth = manager_for_open(tmp_path, [parent])
    auth.principal.return_value.agents = (
        [change.removeprefix("only_")] if change.startswith("only_") else list(profiles)
    )
    original = {"local": object()}
    manager.agent_registry = lambda: (profiles, original)
    binding = AsyncMock(return_value={"state": "unbound"})
    manager.ports = replace(manager.ports, agent_started=binding)
    native.available = True
    native.catalog.side_effect = [[parent], [parent, child], [parent, started]]
    opened = AsyncMock(return_value={**child, "tab_of": parent["pane_id"]})
    monkeypatch.setattr("kirabridge.platform_adapters.macos.terminal_tab.open_tab", opened)
    args = SessionOpen(
        cwd=str(tmp_path),
        tab_of=None if change == "window" else {"pane_id": parent["pane_id"], "expected_pid": 777},
        argv=[str(executable), "one message"],
    )
    if change != "identical":
        with pytest.raises(BridgeError) as error:
            await manager.open("chatgpt", args, task_id="alias-refused")
        assert error.value.code == "visible_target_ambiguous"
        opened.assert_not_awaited()
        native.open.assert_not_awaited()
        native.send_confirmed.assert_not_awaited()
        binding.assert_not_awaited()
        return
    result = await manager.open("chatgpt", args, task_id="alias-child")
    assert result["pane_id"] == child["pane_id"] and result["agent_pid"] == 901
    opened.assert_awaited_once()
    native.send_confirmed.assert_awaited_once()
    assert native.send_confirmed.await_args.args[0] == child
    assert native.send_confirmed.await_args.args[1] == f"{executable} 'one message'"
    binding.assert_awaited_once_with("chatgpt", "claude", {**started, "agent_pid": 901})
