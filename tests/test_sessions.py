import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from test_terminal_window_creation import product  # noqa: F401 -- complete synthetic window proof

from kirabridge.bridge_core.models import BridgeError
from kirabridge.session_manager import SessionInput, SessionManager, SessionOpen


def _catalog_process(output):
    stdout = asyncio.StreamReader()
    stdout.feed_data(output.encode())
    stdout.feed_eof()
    return SimpleNamespace(stdout=stdout, returncode=0, wait=AsyncMock(return_value=0))


async def test_native_catalog_binds_window_tty_and_unambiguous_root_pid(bridge, monkeypatch):
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.sys", SimpleNamespace(platform="darwin")
    )
    manager = SessionManager(bridge.sessions.ports)

    async def native(*args, **kwargs):
        return [
            {"window_id": 123, "tty": "/dev/ttys004", "busy": True},
            {"window_id": 124, "tty": "/dev/ttys005", "busy": False},
        ]

    async def process(*args, **kwargs):
        uid = os.getuid()
        return _catalog_process(
            f"{uid} 345 1 ttys004 /usr/bin/login\n"
            f"{uid} 346 345 ttys004 /bin/zsh\n"
            f"{uid} 347 346 ttys004 /private/path/codex\n"
            f"{uid} 400 1 ttys005 /bin/zsh\n"
            f"{uid} 401 1 ttys005 /bin/zsh\n"
        )

    monkeypatch.setattr(manager.terminal_app, "native", native)
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.asyncio.create_subprocess_exec", process
    )
    rows = await manager.terminal_app.catalog()
    assert len(rows) == 1  # Two possible roots on ttys005 must not be guessed.
    assert rows[0]["pane_id"] == "terminal:123:ttys004"
    assert rows[0]["expected_pid"] == 345
    assert rows[0]["processes"][-1] == {
        "pid": 347,
        "ppid": 346,
        "name": "codex",
        "image": "/private/path/codex",
    }


async def test_idle_only_input_rejects_busy_target_before_transport(bridge, config, monkeypatch):
    config.principals["local"].capabilities += ["session.inspect"]
    target = {"pane_id": "terminal:123:ttys004", "expected_pid": 345, "busy": True}

    async def catalog(principal, *, transport=None):
        return {"sessions": [target]}

    async def no_transport(*args, **kwargs):
        pytest.fail("busy target must never receive input")

    monkeypatch.setattr(bridge.sessions, "catalog", catalog)
    monkeypatch.setattr(bridge.sessions.terminal_app, "native", no_transport)
    with pytest.raises(BridgeError, match="idle shell"):
        await bridge.sessions.send(
            "local",
            SessionInput(
                pane_id=target["pane_id"],
                expected_pid=345,
                text="printf harmless",
                require_idle=True,
            ),
        )


@pytest.mark.asyncio
async def test_exact_session_input_and_capture_on_private_real_tmux(bridge, config, tmp_path):
    tmux = shutil.which("tmux")
    if not tmux:
        pytest.skip("tmux not installed")
    config.principals["local"].capabilities += ["session.inspect", "session.input"]
    bridge.terminal.environment["PATH"] = (
        str(__import__("pathlib").Path(tmux).parent) + ":" + bridge.terminal.environment["PATH"]
    )
    socket = "kb-test-" + uuid.uuid4().hex
    manager = SessionManager(bridge.sessions.ports, socket_name=socket)
    fixture = tmp_path / "receiver.py"
    fixture.write_text(
        "import time\nprint('SESSION_READY',flush=True)\nline=input()\n"
        "print('RECEIVED:'+line,flush=True)\ntime.sleep(10)\n"
    )
    await asyncio.to_thread(
        subprocess.run,
        [tmux, "-L", socket, "new-session", "-d", "-s", "fixture", sys.executable, str(fixture)],
        check=True,
    )
    try:
        listed = await manager.catalog("local")
        selected = listed["sessions"][0]
        args = SessionInput(
            pane_id=selected["pane_id"],
            expected_pid=selected["expected_pid"],
            text="harmless session test",
        )
        with pytest.raises(BridgeError):
            await manager.send("other", args)
        with pytest.raises(BridgeError, match="exact current"):
            await manager.send(
                "local", args.model_copy(update={"expected_pid": args.expected_pid + 100000})
            )
        sent = await manager.send("local", args)
        assert sent["input_handed_to_transport"] and not sent["agent_processed"]
        async with asyncio.timeout(3):
            while True:
                captured = await manager.read("local", args.pane_id, args.expected_pid)
                if "RECEIVED:harmless session test" in captured["text"]:
                    break
                await asyncio.sleep(0.03)
    finally:
        await asyncio.to_thread(subprocess.run, [tmux, "-L", socket, "kill-server"], check=False)


@pytest.mark.asyncio
async def test_native_session_selection_read_and_input(bridge, config, monkeypatch):
    config.principals["local"].capabilities += ["session.inspect", "session.input"]
    manager = SessionManager(bridge.sessions.ports)
    selected = {
        "pane_id": "terminal:123:ttys004",
        "expected_pid": 345,
        "tty": "/dev/ttys004",
        "transport": "terminal_app",
    }
    calls = []

    async def catalog(principal, *, transport=None):
        bridge.security.principal(principal, "session.inspect")
        return {"sessions": [selected]}

    screen = {"text": "read-output"}

    async def native(source, *, mutation=False):
        calls.append((source, mutation))
        return screen["text"] if not mutation else {"sent": True}

    monkeypatch.setattr(manager, "catalog", catalog)
    monkeypatch.setattr(manager.terminal_app, "native", native)
    monkeypatch.setattr(
        manager.terminal_app,
        "process_identity",
        AsyncMock(
            return_value=f"{__import__('os').getuid()} ttys004 Sun Nov 1 12:00:00 2026 1 /bin/zsh"
        ),
    )
    with pytest.raises(BridgeError, match="exact current"):
        await manager.read("local", selected["pane_id"], 346)
    assert not calls
    result = await manager.read("local", selected["pane_id"], 345)
    assert result["text"] == "read-output"
    args = SessionInput(
        **{k: selected[k] for k in ("pane_id", "expected_pid")}, text='hello "quoted"\nline'
    )
    with pytest.raises(BridgeError, match="single-line"):
        await manager.send("local", args.model_copy(update={"submit": False}))
    screen["text"] = "➜  ~ \n\n"  # an empty shell prompt: the only state input may go to
    sent = await manager.send("local", args)
    assert sent["input_handed_to_transport"] and not sent["agent_processed"]
    assert calls[-1][1] is True
    assert 'hello \\"quoted\\"\\nline' in calls[-1][0]
    # The exact observed screen is frozen inside the same native call as doScript.
    assert "Selected terminal input changed" in calls[-1][0]


@pytest.mark.parametrize(
    "screen_text", ["➜  ~ git push --force", '➜  ~ echo "half typed', "read-output"]
)
async def test_raw_native_send_never_appends_to_existing_input(
    bridge, config, monkeypatch, screen_text
):
    config.principals["local"].capabilities += ["session.inspect", "session.input"]
    manager = SessionManager(bridge.sessions.ports)
    selected = {
        "pane_id": "terminal:123:ttys004",
        "expected_pid": 345,
        "tty": "/dev/ttys004",
        "transport": "terminal_app",
    }
    mutations = []

    async def catalog(principal, *, transport=None):
        return {"sessions": [selected]}

    async def native(source, *, mutation=False):
        if mutation:
            mutations.append(source)
            return {"sent": True}
        return screen_text

    monkeypatch.setattr(manager, "catalog", catalog)
    monkeypatch.setattr(manager.terminal_app, "native", native)
    monkeypatch.setattr(
        manager.terminal_app,
        "process_identity",
        AsyncMock(
            return_value=f"{__import__('os').getuid()} ttys004 Sun Nov 1 12:00:00 2026 1 /bin/zsh"
        ),
    )
    args = SessionInput(pane_id=selected["pane_id"], expected_pid=345, text="printf harmless")
    with pytest.raises(BridgeError) as refused:
        await manager.send("local", args)
    assert refused.value.code == "visible_input_not_empty"
    assert not mutations, "text must not reach doScript while the input line is not empty"


@pytest.mark.asyncio
async def test_native_open_checks_authority_and_quotes_command(
    bridge,
    config,
    monkeypatch,
    native_session_platform,
    product,  # noqa: F811 -- synthetic fixture
):
    scene, leaf, events, receipt, created = product
    manager = SessionManager(bridge.sessions.ports, terminal_app=leaf)
    observer = leaf.system_transport.request

    async def observe(operation, arguments, *, principal):
        assert principal == "local"
        # The reusable fake scene has a fixed observer subject; the manager's
        # actual window authority and transport principal remain local.
        return await observer(operation, arguments, principal="chatgpt")

    leaf.system_transport.request = observe
    with pytest.raises(BridgeError):
        await manager.open("local", SessionOpen(cwd="/"))
    assert not events and leaf.native.await_count == 0
    from pathlib import Path

    cwd = str(Path(config.principals["local"].roots[0]) / "quoted ' directory")
    Path(cwd).mkdir()
    scene.workspace = cwd
    selected = {
        "pane_id": "terminal:123:ttys004",
        "expected_pid": 345,
        "tty": receipt["tty"],
        "busy": False,
    }
    leaf.catalog = AsyncMock(return_value=[selected])
    monkeypatch.setattr(manager, "read", AsyncMock(return_value={"text": "KiraBridge visible % "}))
    args = SessionOpen(cwd=cwd, argv=[sys.executable, "-c", "print('hello')"])

    async def sent(row, text, identity, *, expected_cwd, before_transport):
        assert row == selected and text == shlex.join(args.argv)
        assert identity == await scene.identity(selected["expected_pid"], detailed=True)
        assert expected_cwd == cwd
        await before_transport()  # Exercise the real TerminalWindowProof.verify on the fake scene.
        events.append("argv")
        return {"sent": True}

    leaf.send_confirmed = AsyncMock(side_effect=sent)
    token = bridge.security.grant_window("local", "explicit-new-window", args)
    args = args.model_copy(update={"window_authorization": token})
    with bridge.store.transaction():
        bridge.security.consume_window("local", "explicit-new-window", args)
    result = await manager.open("local", args, task_id="explicit-new-window", on_created=created)
    assert result["opened"] and result["expected_pid"] == selected["expected_pid"]
    assert result["pane_id"] == selected["pane_id"] and result["tty"] == selected["tty"]
    assert result["separate_window"] and result["creation_receipt"]["physical_window"]
    creations = [
        call.args[0]
        for call in leaf.native.await_args_list
        if "const tab=app.doScript(" in call.args[0]
    ]
    assert len(creations) == 1 and json.dumps("cd -- " + shlex.quote(cwd)) in creations[0]
    assert events == ["create", "receipt", "focus", "tag", "move", "argv"]
    assert leaf.native.await_count == 4  # One creation, then focus/tag/move on its exact TTY.
    leaf.send_confirmed.assert_awaited_once()
    assert {operation for operation, _ in scene.calls} >= {
        "apps.list",
        "apps.inspect",
        "windows.list",
        "accessibility.inspect",
    }
    with pytest.raises(BridgeError) as exc:
        await manager.open("local", args, task_id="explicit-new-window")
    assert exc.value.code == "window_already_dispatched" and leaf.native.await_count == 4
    leaf.send_confirmed.assert_awaited_once()


@pytest.mark.parametrize(
    "argv", [[], ["codex"], ["/bin/sh", "-c", "grok"], ["/usr/bin/osascript", "-e", "anything"]]
)
async def test_no_window_for_shell_or_wrapper_without_trusted_operator_grant(
    bridge, config, monkeypatch, argv
):
    calls = []

    async def native(*args, **kwargs):
        calls.append(args)
        raise AssertionError("No window creation allowed")

    monkeypatch.setattr(bridge.sessions.terminal_app, "native", native)
    args = SessionOpen(
        cwd=config.principals["local"].roots[0],
        argv=argv,
        window_authorization="agent-claims-user-approved",
    )
    with pytest.raises(BridgeError) as exc:
        await bridge.sessions.open("local", args, task_id="untrusted")
    assert exc.value.code == "window_request_required"
    assert not calls


def test_window_grant_is_bound_to_exact_request_principal_and_task(bridge, config):
    args = SessionOpen(cwd=config.principals["local"].roots[0])
    token = bridge.security.grant_window("local", "explicit-window", args)
    authorized = args.model_copy(update={"window_authorization": token})
    for principal, task_id, changed in [
        ("other", "explicit-window", authorized),
        ("local", "different-window", authorized),
        ("local", "explicit-window", authorized.model_copy(update={"argv": ["grok"]})),
    ]:
        with bridge.store.transaction(), pytest.raises(BridgeError):
            bridge.security.consume_window(principal, task_id, changed)
    with bridge.store.transaction():
        bridge.security.consume_window("local", "explicit-window", authorized)
    with bridge.store.transaction(), pytest.raises(BridgeError):
        bridge.security.consume_window("local", "explicit-window", authorized)


def test_card_profile_identity_cannot_borrow_a_grant_or_use_the_standard_window_path(
    bridge, config
):
    from kirabridge.session_manager import CardLaunchProfile

    args = SessionOpen(
        cwd=config.principals["local"].roots[0],
        argv=["/bin/echo", "--model", "fixture"],
        launch_profile=CardLaunchProfile(
            id="claude", executable="/bin/echo", profile_sha256="a" * 64
        ),
    )
    task_id = "explicit-profile-window"
    with pytest.raises(BridgeError, match="local operator"):
        bridge.security.grant_window("other", task_id, args)
    with pytest.raises(BridgeError, match="local operator grant"):
        bridge.security.validate_window("local", task_id, args)
    grant = bridge.security.grant_window("local", task_id, args)
    changed = args.launch_profile.model_copy(update={"id": "local"})
    forged = args.model_copy(update={"launch_profile": changed, "window_authorization": grant})
    with bridge.store.transaction(), pytest.raises(BridgeError):
        bridge.security.consume_window("local", task_id, forged)
    exact = args.model_copy(update={"window_authorization": grant})
    with bridge.store.transaction():
        bridge.security.consume_window("local", task_id, exact)
    bridge.security.validate_window("local", task_id, exact)
    with pytest.raises(BridgeError):
        bridge.security.validate_window("other", task_id, exact)


async def test_expired_window_grant_cannot_reach_the_transport(bridge, config, monkeypatch):
    args = SessionOpen(cwd=config.principals["local"].roots[0])
    token = bridge.security.grant_window("local", "expired-window", args)
    args = args.model_copy(update={"window_authorization": token})
    with bridge.store.transaction():
        bridge.security.consume_window("local", "expired-window", args)
        bridge.store.db.execute("UPDATE approvals SET expires=0 WHERE task_id='expired-window'")

    async def forbidden(*args, **kwargs):
        raise AssertionError("Expired grant must not start any window")

    monkeypatch.setattr(bridge.sessions.terminal_app, "native", forbidden)
    with pytest.raises(BridgeError) as exc:
        await bridge.sessions.open("local", args, task_id="expired-window")
    assert exc.value.code == "window_request_required"


@pytest.mark.parametrize("action", ["insert", "return"])
async def test_native_two_step_scripts_compile_without_executing_ui(
    bridge, monkeypatch, tmp_path, action
):
    compiler = shutil.which("osacompile") or shutil.which("node")
    if not compiler:
        pytest.skip("No JavaScript syntax compiler available")
    scripts = []

    async def selected(*args):
        return {"pane_id": "terminal:123:ttys004", "expected_pid": 345}

    async def capture(source, **kwargs):
        scripts.append(source)
        return {}

    bridge.config.principals["local"].capabilities.append("session.inspect")
    monkeypatch.setattr(bridge.sessions, "selected", selected)
    monkeypatch.setattr(bridge.sessions.terminal_app, "native", capture)
    if action == "insert":
        await bridge.sessions.insert(
            "local",
            SessionInput(
                pane_id="terminal:123:ttys004",
                expected_pid=345,
                text='Quoted " ä🙂\\\nKB-END-static',
                submit=False,
            ),
        )
    else:
        await bridge.sessions.press_return("local", "terminal:123:ttys004", 345)
    source = tmp_path / "native.js"
    source.write_text(scripts[0])
    command = [compiler, "-l", "JavaScript", "-o", str(tmp_path / "compiled.scpt"), str(source)]
    if compiler.endswith("node"):
        command = [compiler, "--check", str(source)]
    compiled = await asyncio.to_thread(
        subprocess.run, command, capture_output=True, text=True, timeout=10
    )
    assert compiled.returncode == 0, compiled.stderr


async def test_ended_shell_windows_do_not_make_the_catalog_incomplete(bridge, monkeypatch):
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.sys", SimpleNamespace(platform="darwin")
    )
    manager = SessionManager(bridge.sessions.ports)

    async def native(*args, **kwargs):
        return [
            {"window_id": 123, "tty": "/dev/ttys004", "busy": False, "miniaturized": False},
            {"window_id": 124, "tty": "/dev/ttys005", "busy": False, "miniaturized": True},
        ]

    async def process(*args, **kwargs):
        # ttys005 has no process at all: its shell ended and the window only remains.
        return _catalog_process(f"{os.getuid()} 400 1 ttys004 /bin/zsh\n")

    monkeypatch.setattr(manager.terminal_app, "native", native)
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.asyncio.create_subprocess_exec", process
    )
    rows = await manager.terminal_app.catalog()
    assert [row["pane_id"] for row in rows] == ["terminal:123:ttys004"]
    assert manager.terminal_app.last_catalog_incomplete is False
    assert rows[0]["miniaturized"] is False


async def test_orphaned_background_job_is_not_a_second_shell_root(bridge, monkeypatch):
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.sys", SimpleNamespace(platform="darwin")
    )
    manager = SessionManager(bridge.sessions.ports)

    async def native(*args, **kwargs):
        return [{"window_id": 123, "tty": "/dev/ttys004", "busy": False}]

    async def process(*args, **kwargs):
        uid = os.getuid()
        return _catalog_process(
            f"{uid} 345 1 ttys004 /usr/bin/login\n"
            f"{uid} 346 345 ttys004 /bin/zsh\n"
            # nohup/ssh -f job handed over to launchd: parent 1, not a second shell
            f"{uid} 777 1 ttys004 /usr/bin/ssh\n"
        )

    monkeypatch.setattr(manager.terminal_app, "native", native)
    monkeypatch.setattr(
        "kirabridge.platform_adapters.terminal_app.asyncio.create_subprocess_exec", process
    )
    rows = await manager.terminal_app.catalog()
    assert [row["expected_pid"] for row in rows] == [345]
    assert manager.terminal_app.last_catalog_incomplete is False
    # The orphan is still reported as a process, so the window is not an idle shell.
    assert 777 in {process["pid"] for process in rows[0]["processes"]}
