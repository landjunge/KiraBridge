import contextlib
import importlib.util
import io
import json
import os
import plistlib
import select
import shlex
import sqlite3
import subprocess
import sys
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import request


@pytest.fixture
def installer():
    path = Path(__file__).parents[1] / "installer/install.py"
    spec = importlib.util.spec_from_file_location("install_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_busy_guard_prevents_switch_without_touching_tasks(installer, bridge, config, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("data_dir = " + json.dumps(str(config.state_path)))
    value = request("file.list", {"path": config.principals["local"].roots[0]})
    bridge.prepare("local", value)
    with pytest.raises(RuntimeError, match="BUSY"):
        with installer.idle_guard(path):
            pytest.fail("must not enter activation")
    assert bridge.store.get(value.task_id, "local")["state"] == "created"


def _idle_guard_fixture(
    tmp_path,
    *,
    other_task=False,
    other_task_state="queued",
    other_task_operation="file.list",
    receiver=False,
    team_work=False,
):
    state = tmp_path / "state"
    state.mkdir()
    db = sqlite3.connect(state / "bridge.sqlite3")
    db.executescript(
        "CREATE TABLE tasks(id TEXT PRIMARY KEY, principal TEXT, operation TEXT, state TEXT, "
        "args TEXT, evidence TEXT, lease_owner TEXT, lease_until REAL);"
        "CREATE TABLE events(seq INTEGER PRIMARY KEY, task_id TEXT, state TEXT, evidence TEXT);"
        "CREATE TABLE message_jobs(message_id TEXT PRIMARY KEY, state TEXT);"
        "CREATE TABLE queue_holds(queue_id TEXT, item_id TEXT);"
        "CREATE TABLE queue_withdrawals(queue_id TEXT, item_id TEXT);"
        "CREATE TABLE visible_handoffs(id TEXT, message_id TEXT, state TEXT);"
        "CREATE TABLE team_work(id TEXT PRIMARY KEY, state TEXT);"
    )
    task_id = "visible-install-attempt"
    evidence = {
        "execution_route": "visible_terminal",
        "pane_id": "terminal:42:ttys001",
        "expected_pid": 222,
        "tty": "/dev/ttys001",
    }
    db.execute(
        "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",
        (
            task_id,
            "codex",
            "terminal.visible",
            "running",
            json.dumps({"pane_id": evidence["pane_id"], "expected_pid": 222}),
            json.dumps(evidence),
            "core-owner",
            4_000_000_000,
        ),
    )
    db.execute(
        "INSERT INTO events(task_id,state,evidence) VALUES(?,?,?)",
        (task_id, "running", json.dumps(evidence)),
    )
    if other_task:
        db.execute(
            "INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?)",
            (
                "unrelated-task",
                "codex",
                other_task_operation,
                other_task_state,
                "{}",
                "{}",
                None,
                None,
            ),
        )
    if receiver:
        db.execute("INSERT INTO message_jobs VALUES('receiver-job','queued')")
    if team_work:
        db.execute("INSERT INTO team_work VALUES('team-job','processing_result')")
    db.commit()
    db.close()
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(state)))
    return config, task_id


def _job_guard(
    installer, monkeypatch, tmp_path, job_state, *, handoff=None, withdrawn=False, hold=False
):
    config, task_id = _idle_guard_fixture(tmp_path)
    db = sqlite3.connect(tmp_path / "state" / "bridge.sqlite3")
    db.execute("INSERT INTO message_jobs VALUES('m1',?)", (job_state,))
    if handoff:
        db.execute(
            "INSERT INTO visible_handoffs VALUES('h1','m1',?)",
            ("unknown" if handoff == "unknown+sent" else handoff,),
        )
    if handoff == "unknown+sent":
        db.execute("UPDATE visible_handoffs SET state='unknown'")
        db.execute("INSERT INTO visible_handoffs VALUES('h2','m1','sent')")
    if withdrawn:
        db.execute("INSERT INTO queue_withdrawals VALUES('messages','m1')")
    if hold:
        db.execute("INSERT INTO queue_holds VALUES('messages','m1')")
    db.commit()
    db.close()
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    return config


def test_unknown_handoff_job_is_reported_not_busy(installer, monkeypatch, tmp_path):
    config = _job_guard(installer, monkeypatch, tmp_path, "queued", handoff="unknown")
    lines = []
    monkeypatch.setattr(installer, "report", lambda kind, msg, **kw: lines.append((kind, msg)))
    with installer.idle_guard(config):
        pass
    assert any(k == "warn" and "m1" in m and "kein Neuversand" in m for k, m in lines)


def test_withdrawn_job_is_not_busy_and_reported(installer, monkeypatch, tmp_path):
    config = _job_guard(installer, monkeypatch, tmp_path, "queued", withdrawn=True)
    lines = []
    monkeypatch.setattr(installer, "report", lambda kind, msg, **kw: lines.append((kind, msg)))
    with installer.idle_guard(config):
        pass
    assert any(k == "warn" and "m1" in m for k, m in lines)


def test_held_job_without_unknown_is_not_busy(installer, monkeypatch, tmp_path):
    config = _job_guard(installer, monkeypatch, tmp_path, "queued", hold=True)
    with installer.idle_guard(config):
        pass


def test_legacy_db_without_new_tables_still_busy(installer, monkeypatch, tmp_path):
    config = _job_guard(installer, monkeypatch, tmp_path, "queued")
    db = sqlite3.connect(tmp_path / "state" / "bridge.sqlite3")
    db.executescript(
        "DROP TABLE queue_holds; DROP TABLE queue_withdrawals; DROP TABLE visible_handoffs;"
    )
    db.close()
    with pytest.raises(RuntimeError, match="BUSY"):
        with installer.idle_guard(config):
            pytest.fail("must block")


def test_many_unknown_ids_are_truncated_in_display_only(installer, monkeypatch, tmp_path):
    config = _job_guard(installer, monkeypatch, tmp_path, "queued", withdrawn=True)
    db = sqlite3.connect(tmp_path / "state" / "bridge.sqlite3")
    for i in range(12):
        db.execute("INSERT INTO message_jobs VALUES(?,'queued')", (f"x{i:02d}",))
        db.execute("INSERT INTO queue_withdrawals VALUES('messages',?)", (f"x{i:02d}",))
    db.commit()
    db.close()
    lines = []
    monkeypatch.setattr(installer, "report", lambda kind, msg, **kw: lines.append((kind, msg)))
    with installer.idle_guard(config):
        pass
    assert any("13 unbekannte" in m and "+3 weitere" in m for _, m in lines)


@pytest.mark.parametrize(
    ("job_state", "handoff"),
    [("queued", None), ("queued", "sent"), ("running", "unknown"), ("queued", "unknown+sent")],
)
def test_real_job_work_still_busy(installer, monkeypatch, tmp_path, job_state, handoff):
    config = _job_guard(installer, monkeypatch, tmp_path, job_state, handoff=handoff)
    with pytest.raises(RuntimeError, match="BUSY"):
        with installer.idle_guard(config):
            pytest.fail("must block")


def _authorize_current_terminal_task(installer, monkeypatch, task_id):
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_TASK_ENV, task_id)
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_PRINCIPAL_ENV, "codex")
    monkeypatch.setattr(installer, "_current_tty", lambda: "/dev/ttys001")
    monkeypatch.setattr(installer, "_process_ancestry", lambda: {111, 222, 333})


def test_idle_guard_excludes_only_the_exact_live_visible_terminal_task(
    installer, monkeypatch, tmp_path
):
    config, task_id = _idle_guard_fixture(tmp_path)
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    with installer.idle_guard(config):
        pass


@pytest.mark.parametrize(
    "mutation",
    [
        "missing",
        "malformed-env",
        "wrong-principal",
        "wrong-operation",
        "rollback-operation",
        "expired-lease",
        "nan-lease",
        "wrong-tty",
        "wrong-pid",
        "wrong-session",
        "blank-principal",
        "event-mismatch",
    ],
)
def test_idle_guard_never_excludes_unproven_or_stale_terminal_task(
    installer, monkeypatch, tmp_path, mutation
):
    config, task_id = _idle_guard_fixture(tmp_path)
    db_path = tmp_path / "state/bridge.sqlite3"
    db = sqlite3.connect(db_path)
    if mutation == "wrong-operation":
        db.execute("UPDATE tasks SET operation='file.list' WHERE id=?", (task_id,))
    elif mutation == "rollback-operation":
        db.execute("UPDATE tasks SET operation='installer.rollback' WHERE id=?", (task_id,))
    elif mutation == "expired-lease":
        db.execute("UPDATE tasks SET lease_until=1 WHERE id=?", (task_id,))
    elif mutation == "nan-lease":
        db.execute("UPDATE tasks SET lease_until=? WHERE id=?", (float("nan"), task_id))
    elif mutation == "wrong-session":
        args = json.dumps({"pane_id": "terminal:9:ttys009"})
        db.execute("UPDATE tasks SET args=? WHERE id=?", (args, task_id))
    elif mutation == "blank-principal":
        db.execute("UPDATE tasks SET principal='' WHERE id=?", (task_id,))
    elif mutation == "event-mismatch":
        db.execute("UPDATE events SET evidence='{}' WHERE task_id=?", (task_id,))
    db.commit()
    db.close()
    task_env_id = "missing" if mutation == "missing" else task_id
    _authorize_current_terminal_task(installer, monkeypatch, task_env_id)
    if mutation == "malformed-env":
        monkeypatch.setenv(installer.ACTIVE_TERMINAL_TASK_ENV, task_id + "\n")
    if mutation == "wrong-principal":
        monkeypatch.setenv(installer.ACTIVE_TERMINAL_PRINCIPAL_ENV, "grok")
    if mutation == "wrong-tty":
        monkeypatch.setattr(installer, "_current_tty", lambda: "/dev/ttys099")
    elif mutation == "wrong-pid":
        monkeypatch.setattr(installer, "_process_ancestry", lambda: {111, 333})
    with pytest.raises(RuntimeError, match="BUSY: 1 tasks"):
        with installer.idle_guard(config):
            pytest.fail("unverified task must remain busy")


@pytest.mark.parametrize(
    ("other_task", "receiver", "team_work", "expected"),
    [
        (True, False, False, "BUSY: 1 tasks"),
        (False, True, False, "BUSY: 0 tasks, 1 receiver jobs"),
        (False, False, True, "BUSY: 0 tasks, 0 receiver jobs, 1 team jobs"),
    ],
)
def test_idle_guard_still_blocks_every_other_active_work_item(
    installer, monkeypatch, tmp_path, other_task, receiver, team_work, expected
):
    config, task_id = _idle_guard_fixture(
        tmp_path, other_task=other_task, receiver=receiver, team_work=team_work
    )
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    with pytest.raises(RuntimeError, match=expected):
        with installer.idle_guard(config):
            pytest.fail("other active work must block activation")


@pytest.mark.parametrize("defect", [None, "shell", "agent", "different-parent", "generic-command"])
def test_standalone_native_agent_launch_proof(installer, monkeypatch, defect):
    monkeypatch.setattr(installer.sys, "platform", "darwin")
    uid = os.getuid()
    cli = "/private/test/bin/claude"
    args = {"argv": [cli], "pane_id": "terminal:41:ttys004", "expected_pid": 222}
    identity = f"{uid} ttys004 Thu Dec 24 00:24:57 2026"
    evidence = {
        "evidence_type": "visible_command_posted",
        "execution_route": "visible_terminal",
        "pane_id": args["pane_id"],
        "expected_pid": 222,
        "tty": "/dev/ttys004",
        "shell_identity": identity,
    }
    if defect == "generic-command":
        args["argv"] = ["/bin/zsh", "-c", "echo hi"]

    def fake_ps(argv, **kwargs):
        if "-p" in argv:
            stdout = identity + "\n" if defect != "shell" else f"{uid} ttys005 invalid\n"
        else:
            parent = 999 if defect == "different-parent" else 223
            executable = "/private/test/bin/other" if defect == "agent" else cli
            stdout = (
                f"222 111 {uid} ttys004 -zsh\n"
                f"223 222 {uid} ttys004 /bin/zsh\n"
                f"224 {parent} {uid} ttys004 {executable}\n"
            )
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(installer.subprocess, "run", fake_ps)
    assert installer._native_cli_launch_is_live(args, evidence) is (defect is None)


@pytest.mark.parametrize("defect", [None, "event", "lease", "other-work"])
def test_installer_preserves_verified_cli_but_not_bridge_work(
    installer, monkeypatch, tmp_path, defect
):
    config, task_id = _idle_guard_fixture(tmp_path, other_task=True)
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    monkeypatch.setattr(installer.sys, "platform", "darwin")
    args = {"pane_id": "terminal:43:ttys004", "expected_pid": 444}
    evidence = {"execution_route": "visible_terminal"}
    with sqlite3.connect(tmp_path / "state/bridge.sqlite3") as db:
        db.execute(
            "UPDATE tasks SET operation='terminal.visible', state='running', args=?, "
            "evidence=?, lease_owner='core-owner', lease_until=? WHERE id='unrelated-task'",
            (json.dumps(args), json.dumps(evidence), 1 if defect == "lease" else 4_000_000_000),
        )
        db.execute(
            "INSERT INTO events(task_id,state,evidence) VALUES('unrelated-task','running',?)",
            (json.dumps({} if defect == "event" else evidence),),
        )
        if defect == "other-work":
            db.execute(
                "INSERT INTO tasks VALUES('bridge-work','codex','file.write','running',"
                "'{}','{}',NULL,NULL)"
            )
    monkeypatch.setattr(
        installer, "_native_cli_launch_is_live", lambda a, e: a == args and e == evidence
    )
    if defect is None:
        with installer.idle_guard(config):
            pass
    else:
        with pytest.raises(RuntimeError, match="BUSY"):
            with installer.idle_guard(config):
                pytest.fail("unverified or active Bridge work must not be skipped")
    with sqlite3.connect(tmp_path / "state/bridge.sqlite3") as db:
        assert (
            db.execute("SELECT state FROM tasks WHERE id='unrelated-task'").fetchone()[0]
            == "running"
        )


async def test_task_manager_running_event_is_accepted_by_installer_idle_guard(
    installer, bridge, config, monkeypatch, tmp_path
):
    task_id = "real-store-visible-installer-task"
    pid = installer.os.getpid()
    pane_id = "terminal:42:ttys001"
    tty = "/dev/ttys001"
    config.principals["local"].capabilities.append("session.inspect")
    request_value = request(
        "terminal.visible",
        {
            "argv": ["python3", "-c", "pass"],
            "cwd": config.principals["local"].roots[0],
            "pane_id": pane_id,
            "expected_pid": pid,
        },
        task_id=task_id,
    )
    bridge.prepare("local", request_value)
    bridge.tasks.approve(task_id)
    claimed = bridge.store.claim_exact(bridge.tasks.owner, 30, task_id)
    assert claimed is not None
    config_path = tmp_path / "installer.toml"
    config_path.write_text("data_dir = " + json.dumps(str(config.state_path)))
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_TASK_ENV, task_id)
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_PRINCIPAL_ENV, "local")
    monkeypatch.setattr(installer, "_current_tty", lambda: tty)
    monkeypatch.setattr(installer, "_process_ancestry", lambda: {pid})

    async def execute(task, running, progress):
        evidence = {
            "execution_route": "visible_terminal",
            "pane_id": pane_id,
            "expected_pid": pid,
            "tty": tty,
        }
        await running(evidence)
        with installer.idle_guard(config_path):
            pass
        return {"success": True}

    bridge.tasks.preflight = None
    bridge.tasks.executor = execute
    await bridge.tasks._execute(claimed)
    assert bridge.store.get(task_id)["state"] == "completed"


@pytest.mark.skipif(os.name != "posix", reason="PTY and process ancestry require POSIX")
def test_process_ancestry_reads_real_pty_and_live_parent_chain(installer):
    import pty

    master, slave = pty.openpty()
    tty = os.ttyname(slave)
    source = Path(installer.__file__).resolve()
    code = (
        "import importlib.util,json,os\n"
        "p=" + repr(str(source)) + "\n"
        "s=importlib.util.spec_from_file_location('install_probe',p)\n"
        "m=importlib.util.module_from_spec(s)\n"
        "s.loader.exec_module(m)\n"
        "print(json.dumps({'pid':os.getpid(),'tty':m._current_tty(),'parents':sorted(m._process_ancestry())}))\n"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code],
        stdin=slave,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    os.close(slave)
    try:
        stdout, stderr = child.communicate(timeout=10)
    finally:
        os.close(master)
    assert child.returncode == 0, stderr
    observed = json.loads(stdout)
    assert observed["tty"] == tty
    assert child.pid == observed["pid"] and child.pid in observed["parents"]
    assert os.getpid() in observed["parents"]


@pytest.mark.skipif(os.name != "posix", reason="PTY process start gate requires POSIX")
async def test_owned_process_start_gate_waits_until_running_evidence_commit(tmp_path):
    import pty

    from kirabridge.platform_adapters import reap_process, spawn_process

    master, slave = pty.openpty()
    directory_fd = os.open(tmp_path, os.O_RDONLY)
    process = None
    try:
        process = await spawn_process(
            [sys.executable, "-c", "print('GATED_EXEC_STARTED')"],
            directory_fd,
            {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)},
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_gated=True,
        )
        os.close(directory_fd)
        directory_fd = -1
        assert process.returncode is None
        assert not select.select([master], [], [], 0.1)[0]
        gate_fd = process._kirabridge_start_gate_fd
        os.close(gate_fd)
        process._kirabridge_start_gate_fd = None
        await process.wait()
        output = bytearray()
        while select.select([master], [], [], 0.05)[0]:
            try:
                output.extend(os.read(master, 4096))
            except OSError:
                break
        assert process.returncode == 0
        assert b"GATED_EXEC_STARTED" in output
    finally:
        if process is not None and process.returncode is None:
            await reap_process(process)
            gate_fd = getattr(process, "_kirabridge_start_gate_fd", None)
            if gate_fd is not None:
                os.close(gate_fd)
        if directory_fd != -1:
            os.close(directory_fd)
        os.close(master)
        os.close(slave)


@pytest.mark.skipif(os.name != "posix", reason="owned PTY process trees require POSIX")
async def test_owned_process_running_failure_never_releases_start_gate(tmp_path):
    from kirabridge.platform_adapters.linux.owned_terminal import LinuxOwnedTerminal

    marker = tmp_path / "must-not-run"
    directory_fd = os.open(tmp_path, os.O_RDONLY)
    terminal = LinuxOwnedTerminal()

    async def reject_running(_evidence):
        raise RuntimeError("running evidence was not committed")

    try:
        with pytest.raises(RuntimeError, match="running evidence"):
            await terminal.execute_argv(
                [
                    sys.executable,
                    "-c",
                    "from pathlib import Path; Path(" + repr(str(marker)) + ").write_text('bad')",
                ],
                directory_fd,
                {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)},
                timeout=5,
                max_output=1024,
                running=reject_running,
            )
    finally:
        os.close(directory_fd)
    assert not marker.exists()


def test_installer_with_missing_stdin_tty_reports_busy(installer, tmp_path):
    config, task_id = _idle_guard_fixture(tmp_path)
    code = (
        "import importlib.util,pathlib\n"
        "p=" + repr(str(Path(installer.__file__).resolve())) + "\n"
        "s=importlib.util.spec_from_file_location('install_probe',p)\n"
        "m=importlib.util.module_from_spec(s)\n"
        "s.loader.exec_module(m)\n"
        "with m.idle_guard(pathlib.Path(" + repr(str(config)) + ")): print('UNSAFE')\n"
    )
    environment = os.environ.copy()
    environment[installer.ACTIVE_TERMINAL_TASK_ENV] = task_id
    environment[installer.ACTIVE_TERMINAL_PRINCIPAL_ENV] = "codex"
    result = subprocess.run(
        [sys.executable, "-c", code],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
        timeout=10,
        check=False,
    )
    assert result.returncode != 0
    assert "BUSY: 1 tasks" in result.stderr


@pytest.mark.skipif(sys.platform != "darwin", reason="visible-terminal pane identity is macOS-only")
def test_missing_ps_command_keeps_real_shell_task_busy(installer, tmp_path):
    import pty

    config, task_id = _idle_guard_fixture(tmp_path)
    master, slave = pty.openpty()
    tty = os.ttyname(slave)
    pane_id = "terminal:42:" + os.path.basename(tty)
    code = (
        "import importlib.util,pathlib,sys,os\n"
        "p=" + repr(str(Path(installer.__file__).resolve())) + "\n"
        "s=importlib.util.spec_from_file_location('install_probe',p)\n"
        "m=importlib.util.module_from_spec(s)\n"
        "s.loader.exec_module(m)\n"
        "print('READY',flush=True)\n"
        "os.read(0,1)\n"
        "try:\n"
        "    with m.idle_guard(pathlib.Path(" + repr(str(config)) + ")): print('UNSAFE')\n"
        "except RuntimeError as e:\n"
        "    print(str(e),flush=True)\n"
        "    sys.exit(4)\n"
    )
    environment = os.environ.copy()
    environment["PATH"] = ""
    environment[installer.ACTIVE_TERMINAL_TASK_ENV] = task_id
    environment[installer.ACTIVE_TERMINAL_PRINCIPAL_ENV] = "codex"
    command = shlex.quote(sys.executable) + " -c " + shlex.quote(code) + "; /bin/sleep 0.1"
    shell = subprocess.Popen(
        ["/bin/sh", "-c", command],
        stdin=slave,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=environment,
        cwd=tmp_path,
    )
    try:
        assert shell.stdout.readline().strip() == "READY"
        evidence = {
            "execution_route": "visible_terminal",
            "pane_id": pane_id,
            "expected_pid": shell.pid,
            "tty": tty,
        }
        db = sqlite3.connect(tmp_path / "state/bridge.sqlite3")
        db.execute(
            "UPDATE tasks SET args=?,evidence=?,lease_until=? WHERE id=?",
            (
                json.dumps({"pane_id": pane_id, "expected_pid": shell.pid}),
                json.dumps(evidence),
                4_000_000_000,
                task_id,
            ),
        )
        db.execute(
            "UPDATE events SET evidence=? WHERE task_id=? AND state='running'",
            (json.dumps(evidence), task_id),
        )
        db.commit()
        db.close()
        os.write(master, b"x\n")
        stdout, stderr = shell.communicate(timeout=10)
    finally:
        if shell.poll() is None:
            shell.kill()
            shell.wait(timeout=5)
        os.close(master)
        os.close(slave)
    assert "UNSAFE" not in stdout, (stdout, stderr)
    assert "BUSY: 1 tasks" in stdout


@pytest.mark.parametrize(
    ("state", "operation"),
    [("queued", "terminal.visible"), ("accepted", "terminal.visible"), ("running", "file.list")],
)
def test_second_active_task_always_blocks_even_when_current_task_is_verified(
    installer, monkeypatch, tmp_path, state, operation
):
    config, task_id = _idle_guard_fixture(
        tmp_path,
        other_task=True,
        other_task_state=state,
        other_task_operation=operation,
    )
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    with pytest.raises(RuntimeError, match="BUSY: 1 tasks"):
        with installer.idle_guard(config):
            pytest.fail("the verified task cannot hide a second active task")


@pytest.mark.parametrize("missing", ["ps", "stdin"])
def test_missing_process_or_tty_proof_keeps_current_task_busy(
    installer, monkeypatch, tmp_path, missing
):
    config, task_id = _idle_guard_fixture(tmp_path)
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_TASK_ENV, task_id)
    monkeypatch.setenv(installer.ACTIVE_TERMINAL_PRINCIPAL_ENV, "codex")
    tty = None if missing == "stdin" else "/dev/ttys001"
    monkeypatch.setattr(installer, "_current_tty", lambda: tty)
    if missing == "ps":
        monkeypatch.setattr(
            installer.subprocess,
            "run",
            lambda *args, **kwargs: (_ for _ in ()).throw(FileNotFoundError("ps unavailable")),
        )
    with pytest.raises(RuntimeError, match="BUSY: 1 tasks"):
        with installer.idle_guard(config):
            pytest.fail("missing provenance must fail closed")


def test_rollback_function_keeps_its_idle_guard(installer, monkeypatch, tmp_path):
    state_root = tmp_path / "state-root"
    state_root.mkdir()
    config, _ = _idle_guard_fixture(state_root, other_task=True)
    root = tmp_path / "install-root"
    root.mkdir()
    current = root / "current.json"
    previous = {
        "config": str(config),
        "launcher": str(root / "launcher"),
        "plist": str(root / "plist"),
        "service": "none",
        "backup": str(root / "unused-backup"),
        "had_wrapper": False,
        "had_plist": False,
        "was_loaded": False,
        "rollback_core_restored": False,
    }
    current.write_text(json.dumps(previous))
    original = current.read_bytes()
    args = SimpleNamespace(
        prefix=root,
        config=config,
        launcher=root / "launcher",
        plist=root / "plist",
        service="none",
    )
    monkeypatch.setattr(installer, "validate_service_owner", lambda _args: None)
    with pytest.raises(RuntimeError, match="BUSY: 2 tasks"):
        installer.rollback(args, _compensating=True)
    assert current.read_bytes() == original


def test_private_atomic_write_rejects_symlink_and_preserves_original(installer, tmp_path):
    target = tmp_path / "real"
    target.write_text("preserve")
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(RuntimeError, match="symlink"):
        installer.atomic(link, "replace")
    assert target.read_text() == "preserve"
    p = tmp_path / "private"
    installer.atomic(p, "private", 0o600)
    assert p.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("override", [False, True])
def test_macos_family_folder_uses_runtime_root_and_preserves_existing_folders(
    installer, monkeypatch, tmp_path, override
):
    from kirabridge import paths

    home = tmp_path.resolve() / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(paths, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)
    documents = home / "Documents"
    legacy = documents / "KiraBridge Family" / "KiraBridge"
    legacy.mkdir(parents=True)
    (legacy / "previous.txt").write_text("leave here")
    documents.chmod(0o707)
    app_support_family = home / "Library" / "Application Support" / "KiraBridge Family"
    family = home / "Selected Family" if override else app_support_family
    if override:
        monkeypatch.setenv("KIRABRIDGE_FAMILY_HOME", str(family))
    family.mkdir(parents=True)
    other = family / "ThreadDesk"
    other.mkdir(parents=True)
    (other / "existing.txt").write_text("keep")
    manifest = family / "family.json"
    manifest.write_text('{"tools": {"threaddesk": {"dir": "ThreadDesk"}}}')
    modes = [p.stat().st_mode for p in (documents, legacy, family, other)]
    release = tmp_path / "release"

    def run(argv, **kwargs):
        assert argv[:4] == [installer.python(release), "-I", "-B", "-c"]
        assert kwargs == {"capture": True, "timeout": 5}
        assert "from kirabridge.paths import tool_root" in argv[-1]
        return json.dumps(str(paths.tool_root())).encode()

    monkeypatch.setattr(installer, "run", run)
    folder = installer.ensure_macos_family_folder(release)
    assert folder == family / "KiraBridge"
    assert folder.is_dir() and folder.stat().st_mode & 0o777 == 0o700
    assert {entry.name for entry in family.iterdir()} == {
        "KiraBridge",
        "ThreadDesk",
        "family.json",
    }
    (folder / "project.txt").write_text("keep too")
    inode = folder.stat().st_ino
    assert installer.ensure_macos_family_folder(release) == folder
    assert folder.stat().st_ino == inode
    assert (other / "existing.txt").read_text() == "keep"
    assert (folder / "project.txt").read_text() == "keep too"
    assert (legacy / "previous.txt").read_text() == "leave here"
    assert json.loads(manifest.read_text()) == {"tools": {"threaddesk": {"dir": "ThreadDesk"}}}
    assert not paths.layout_active()
    assert [p.stat().st_mode for p in (documents, legacy, family, other)] == modes
    assert app_support_family.exists() is (not override)


def test_macos_family_folder_creates_missing_runtime_ancestors_safely(
    installer, monkeypatch, tmp_path
):
    from kirabridge import paths

    home = tmp_path.resolve() / "fresh-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setattr(paths, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.delenv("KIRABRIDGE_FAMILY_HOME", raising=False)
    release = tmp_path / "release"
    expected = home / "Library/Application Support/KiraBridge Family/KiraBridge"
    assert not expected.exists()

    def run(argv, **kwargs):
        assert argv[:4] == [installer.python(release), "-I", "-B", "-c"]
        assert kwargs == {"capture": True, "timeout": 5}
        return json.dumps(str(paths.tool_root())).encode()

    monkeypatch.setattr(installer, "run", run)

    folder = installer.ensure_macos_family_folder(release)

    assert folder == expected and folder.is_dir()
    for path in (
        home / "Library",
        home / "Library/Application Support",
        home / "Library/Application Support/KiraBridge Family",
        folder,
    ):
        assert path.stat().st_mode & 0o777 == 0o700
    assert not (folder / "tool.json").exists()
    assert not paths.layout_active()


@pytest.mark.parametrize(
    "mode", ["desktop-default", "explicit", "full-access", "core-only", "linux"]
)
def test_config_workspace_and_family_discovery_are_independent(
    installer, monkeypatch, tmp_path, mode
):
    home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: home)
    target = tmp_path / "explicit" if mode == "explicit" else home / "workspace/KiraBridge"
    args = SimpleNamespace(
        prefix=tmp_path / "install",
        config=tmp_path / "config/settings.toml",
        desktop=mode in {"desktop-default", "full-access", "explicit"},
        full_access=mode == "full-access",
        workspace=target,
    )
    monkeypatch.setattr(
        installer,
        "sys",
        SimpleNamespace(platform="linux" if mode == "linux" else "darwin", stderr=sys.stderr),
    )
    monkeypatch.setattr(
        installer,
        "ensure_macos_family_folder",
        lambda *_args: pytest.fail("fresh policy must not discover or grant Family paths"),
    )
    monkeypatch.setattr(installer, "run", lambda *a, **k: b'["file.read"]')
    installer.fresh_config(args, tmp_path / "release")
    config = tomllib.loads(args.config.read_text())
    expected = "/" if args.full_access else str(target.resolve())
    for principal in config["principals"].values():
        for key in ("roots", "read_roots", "terminal_roots"):
            assert principal[key] == [expected]
    assert config["data_dir"] == str(args.prefix / "data")
    assert not (home / "Documents").exists()


@pytest.mark.parametrize("component", ["parent", "family", "product"])
def test_macos_family_folder_refuses_links_and_preserves_their_targets(
    installer, monkeypatch, tmp_path, component
):
    parent = tmp_path.resolve() / "Application Support"
    family = parent / "KiraBridge Family"
    folder = family / "KiraBridge"
    link = {"parent": parent, "family": family, "product": folder}[component]
    link.parent.mkdir(parents=True, exist_ok=True)
    target = tmp_path / "unrelated"
    target.mkdir()
    (target / "existing.txt").write_text("keep")
    link.symlink_to(target, target_is_directory=True)
    release = tmp_path / "release"
    monkeypatch.setattr(installer, "run", lambda *a, **k: json.dumps(str(folder)).encode())
    with pytest.raises(RuntimeError, match="(?i)symlink"):
        installer.ensure_macos_family_folder(release)
    assert link.is_symlink() and set(target.iterdir()) == {target / "existing.txt"}
    assert (target / "existing.txt").read_text() == "keep"


@pytest.mark.parametrize("component", ["parent", "family", "product"])
def test_macos_family_folder_refuses_writable_family_destination(
    installer, monkeypatch, tmp_path, component
):
    parent = tmp_path.resolve() / "Application Support"
    family = parent / "KiraBridge Family"
    folder = family / "KiraBridge"
    unsafe = {"parent": parent, "family": family, "product": folder}[component]
    unsafe.mkdir(parents=True)
    unsafe.chmod(0o707)
    release = tmp_path / "release"
    monkeypatch.setattr(installer, "run", lambda *a, **k: json.dumps(str(folder)).encode())

    with pytest.raises(RuntimeError, match="Unsafe"):
        installer.ensure_macos_family_folder(release)

    assert unsafe.stat().st_mode & 0o777 == 0o707
    assert not list(unsafe.iterdir())


def test_family_folder_icon_uses_only_the_manifest_pinned_bundle_asset(
    installer, monkeypatch, tmp_path
):
    folder = tmp_path.resolve() / "KiraBridge"
    folder.mkdir()
    release = tmp_path / "release"
    member = "native/KiraBridge.app/Contents/Resources/KiraBridge.icns"
    source = release / member
    source.parent.mkdir(parents=True)
    source.write_bytes(b"candidate icon fixture")
    calls = []

    def run(argv, **kwargs):
        assert argv[:4] == ["/usr/bin/osascript", "-l", "JavaScript", "-e"]
        assert kwargs == {"capture": True, "timeout": 8}
        assert argv[-4] == str(folder)
        assert Path(argv[-3]).read_bytes() == source.read_bytes()
        assert argv[-2:] == [str(folder.stat().st_dev), str(folder.stat().st_ino)]
        calls.append(argv[-3])
        return b"set\n"

    monkeypatch.setattr(installer, "run", run)
    assert not installer.set_family_folder_icon(folder, release, {})
    with pytest.raises(RuntimeError, match="icon checksum"):
        installer.set_family_folder_icon(folder, release, {"files": {member: "0" * 64}})
    assert not calls
    assert installer.set_family_folder_icon(
        folder, release, {"files": {member: installer.sha(source)}}
    )
    assert len(calls) == 1 and not Path(calls[0]).exists()


def test_upgrade_never_replaces_saved_terminal_grant_or_voice_policy(installer, tmp_path):
    path = tmp_path / "config.toml"
    policy = (
        '[principals.chatgpt]\npermission_level="full"\n'
        'automatic_operations=["session.input"]\n'
        "[session_input_policy]\nenabled=false\nprincipals=[]\n"
        "[voice_messaging]\ntimeout_seconds=60\n"
    )
    path.write_text(policy)
    installer.fresh_config(SimpleNamespace(config=path, full_access=True), tmp_path / "release")
    assert path.read_text() == policy


def test_update_rejects_silent_switch_to_another_config(installer, tmp_path):
    path = tmp_path / "service.plist"
    definition = {
        "Label": installer.LABEL,
        "ProgramArguments": [
            "python",
            "-m",
            "kirabridge.cli",
            "--config",
            str(tmp_path / "original.toml"),
            "serve",
        ],
    }
    original = plistlib.dumps(definition)
    path.write_bytes(original)
    with pytest.raises(RuntimeError, match="expected KiraBridge config"):
        installer.validate_service_owner(
            SimpleNamespace(service="launchd", plist=path, config=tmp_path / "other.toml")
        )
    assert path.read_bytes() == original


def test_previous_health_waits_for_read_only_status_after_transient_timeout(
    installer, monkeypatch, tmp_path
):
    now = 0.0
    calls = []

    def status(release, config, *args, timeout):
        assert args == ("service", "status")
        calls.append(timeout)
        if len(calls) == 1:
            raise installer.subprocess.TimeoutExpired("status", timeout)
        return {"version": "0.8.0rc58", "dispatcher_active": True}

    monkeypatch.setattr(installer, "cli", status)
    monkeypatch.setattr(installer.time, "monotonic", lambda: now)

    def sleep(duration):
        nonlocal now
        now += duration

    monkeypatch.setattr(installer.time, "sleep", sleep)
    health = installer.wait_previous_health(tmp_path / "release", tmp_path / "config", seconds=5)
    assert health["version"] == "0.8.0rc58"
    assert calls == [5, 4.5]


def test_previous_health_default_allows_slow_status_under_load(installer, monkeypatch, tmp_path):
    seen = []

    def status(release, config, *args, timeout):
        seen.append(timeout)
        return {"version": "0.8.0rc58"}

    monkeypatch.setattr(installer, "cli", status)
    health = installer.wait_previous_health(tmp_path / "release", tmp_path / "config")
    assert health["version"] == "0.8.0rc58"
    assert seen == [30]


def test_previous_health_timeout_is_bounded_and_does_not_switch(installer, monkeypatch, tmp_path):
    now = 0.0
    calls = []

    def status(release, config, *args, timeout):
        calls.append(timeout)
        raise installer.subprocess.TimeoutExpired("status", timeout)

    monkeypatch.setattr(installer, "cli", status)
    monkeypatch.setattr(installer.time, "monotonic", lambda: now)

    def sleep(duration):
        nonlocal now
        now += duration

    monkeypatch.setattr(installer.time, "sleep", sleep)
    with pytest.raises(RuntimeError, match="Existing service health unavailable; no switch"):
        installer.wait_previous_health(tmp_path / "release", tmp_path / "config", seconds=1)
    assert len(calls) == 2
    assert calls[-1] == pytest.approx(0.5)


def test_target_readiness_checks_health_without_agent_inventory(installer, monkeypatch, tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('host = "127.0.0.1"\n')
    release = tmp_path / "release"
    source = {
        "source_package_path": str(release / "kirabridge"),
        "source_tree_sha256": "a" * 64,
        "source_file_count": 1,
    }
    health = {
        "version": "0.8.0rc83",
        "dispatcher_active": True,
        "runtime": {**source, "config_sha256": installer.sha(config)},
    }

    def status(target, path, *args, timeout):
        assert (target, path) == (release, config)
        assert args == ("service", "status")
        assert 0 < timeout <= 1
        return health

    monkeypatch.setattr(installer, "cli", status)
    assert (
        installer.wait_health(
            SimpleNamespace(config=config),
            release,
            health["version"],
            expected_source=source,
            seconds=1,
        )
        == health
    )


def test_pinned_release_service_drops_ambient_python_overrides(installer):
    environment = {
        "HOME": "/Users/example",
        "PATH": "/usr/bin:/bin",
        "PYTHONPATH": "/Users/example/.local/share/kirabridge/logic/extension",
        "PYTHONHOME": "/tmp/python",
        "UV_PROJECT_ENVIRONMENT": "/tmp/venv",
        "VIRTUAL_ENV": "/tmp/venv",
        "OPENCODE_SERVER_USERNAME": "operator",
        "OPENCODE_SERVER_PASSWORD": "preserve-me",
    }

    assert installer.pinned_service_environment(environment) == {
        "HOME": "/Users/example",
        "PATH": "/usr/bin:/bin",
        "OPENCODE_SERVER_USERNAME": "operator",
        "OPENCODE_SERVER_PASSWORD": "preserve-me",
    }


@pytest.mark.parametrize(
    "timeout_failure", [False, True], ids=["bootstrap-error", "bootstrap-timeout"]
)
@pytest.mark.parametrize("rollback_failure", [False, True], ids=["rollback-ok", "rollback-fails"])
def test_launchd_failure_restores_previous_definition_without_config_restore(
    installer, tmp_path, monkeypatch, timeout_failure, rollback_failure
):
    prefix = tmp_path / "install"
    prefix.mkdir(mode=0o700)
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(tmp_path / "state")))
    original_config = config.read_bytes()
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    old_launcher = (
        "#!/bin/sh\nexec old-python -m kirabridge.cli --config " + str(config) + ' "$@"\n'
    ).encode()
    launcher.write_bytes(old_launcher)
    plist = tmp_path / "service.plist"
    old_plist = plistlib.dumps(
        {
            "Label": installer.LABEL,
            "EnvironmentVariables": {
                "PYTHONPATH": str(tmp_path / "stale-extension"),
                "PYTHONHOME": str(tmp_path / "python-home"),
                "OPENCODE_SERVER_PASSWORD": "preserve-me",
            },
            "ProgramArguments": [
                "old-python",
                "-m",
                "kirabridge.cli",
                "--config",
                str(config),
                "serve",
                "--transport",
                "http",
            ],
        }
    )
    plist.write_bytes(old_plist)
    release = prefix / "releases/new"
    release.mkdir(parents=True)
    (release / "release.json").write_text(json.dumps({"version": "0.6.0", "commit": "a" * 40}))
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
        full_access=True,
    )
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"version": "0.5.2"})
    monkeypatch.setattr(installer, "wait_health", lambda *a, **kw: {"version": "0.5.2"})
    operations = []
    candidate_environment = []
    monkeypatch.setattr(installer, "stop_service", lambda args: operations.append("stop"))

    failure = (
        installer.subprocess.TimeoutExpired(["SIMULATED launchd bootstrap"], 30)
        if timeout_failure
        else RuntimeError("SIMULATED launchd bootstrap failure")
    )

    def start(args):
        operations.append("start")
        if operations.count("start") == 1:
            candidate_environment.append(
                plistlib.loads(plist.read_bytes()).get("EnvironmentVariables")
            )
            raise failure

    monkeypatch.setattr(installer, "start_service", start)
    if rollback_failure:

        def fail_rollback(*args, **kwargs):
            raise RuntimeError("ROLLBACK guard mismatch token=do-not-print-this")

        monkeypatch.setattr(installer, "rollback", fail_rollback)
        with pytest.raises(RuntimeError, match="Aktivierung fehlgeschlagen") as raised:
            installer.activate(args, release)
        message = str(raised.value)
        assert "SIMULATED launchd bootstrap" in message
        assert "ROLLBACK guard mismatch token=[redacted]" in message
        assert "do-not-print-this" not in message
    else:
        with pytest.raises(type(failure), match="SIMULATED"):
            installer.activate(args, release)
    assert config.read_bytes() == original_config
    assert candidate_environment == [{"OPENCODE_SERVER_PASSWORD": "preserve-me"}]
    if rollback_failure:
        assert (prefix / "current.json").exists()
        assert operations == ["stop", "start"]
    else:
        assert launcher.read_bytes() == old_launcher
        assert plist.read_bytes() == old_plist
        assert not (prefix / "current.json").exists()
        assert operations == ["stop", "start", "stop", "start"]


def test_desktop_chatgpt_rollback_does_not_kickstart_same_service_twice(
    installer, monkeypatch, tmp_path
):
    prefix = tmp_path / "install"
    backup = prefix / "backups/transaction"
    backup.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text("")
    launcher = tmp_path / "launcher"
    launcher.write_text("new launcher")
    plist = tmp_path / "service.plist"
    plist.write_text("new plist")
    (backup / "launcher.before").write_text("old launcher")
    (backup / "service.before.plist").write_text("old plist")
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
    )
    active = {
        "backup": str(backup),
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "installed_wrapper_sha256": installer.sha(launcher),
        "installed_plist_sha256": installer.sha(plist),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": False,
        "previous": None,
        "aux_services": [],
        "desktop": {
            "app": str(installer.SYSTEM_APPLICATIONS / "KiraBridge.app"),
            "services": [{"name": "chatgpt", "changed": True}],
        },
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    kicks, desktop_restores = [], []

    def restore_desktop(api, transaction, journal):
        desktop_restores.append(transaction["desktop"]["services"][0]["name"])

    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: contextlib.nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(installer, "_restart_owned_tunnel", lambda agents: kicks.append(agents))
    monkeypatch.setattr(
        installer,
        "desktop_module",
        lambda args: SimpleNamespace(restore=restore_desktop),
    )
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    installer.rollback(args)

    assert desktop_restores == ["chatgpt"]
    assert kicks == []
    assert not current.exists()


@pytest.mark.parametrize(
    ("resolver_error", "icon_error"), [(False, False), (True, False), (False, True)]
)
def test_desktop_chatgpt_activation_disables_followup_aux_tunnel_restart(
    installer, monkeypatch, tmp_path, resolver_error, icon_error
):
    home = tmp_path.resolve()
    monkeypatch.setattr(Path, "home", lambda: home)
    prefix = tmp_path / "install"
    prefix.mkdir()
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(tmp_path / "data")))
    launcher = tmp_path / "bin/kirabridge"
    plist = tmp_path / "service.plist"
    release = tmp_path / "release"
    release.mkdir()
    (release / "release.json").write_text(json.dumps({"version": "0.8.0rc1", "commit": "a" * 40}))
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="none",
        desktop=True,
    )
    services = [{"name": "chatgpt", "changed": False}]
    observed, reports = [], []
    folder = home / "Library/Application Support/KiraBridge Family/KiraBridge"
    original_config = config.read_bytes()

    def snapshot(*args, desktop_only, local_only):
        assert not desktop_only and not local_only
        return {"services": services}

    def activate_desktop(api, args, release, active, current):
        services[0]["changed"] = True

    monkeypatch.setattr(installer, "require_visible_terminal", lambda *args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda *args: None)
    monkeypatch.setattr(installer, "validate_launcher_owner", lambda *args: None)
    monkeypatch.setattr(installer, "fresh_config", lambda *args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: contextlib.nullcontext())
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(
        installer,
        "desktop_module",
        lambda args: SimpleNamespace(snapshot=snapshot, activate=activate_desktop),
    )

    def sync_aux_services(*args, **kwargs):
        observed.append(kwargs["restart_tunnel"])
        return [], []

    monkeypatch.setattr(installer, "sync_aux_services", sync_aux_services)

    def locate_runtime_family(argv, **kwargs):
        assert services[0]["changed"], "prepare the Family folder after desktop activation"
        assert argv[:4] == [installer.python(release), "-I", "-B", "-c"]
        if resolver_error:
            raise RuntimeError("runtime Family path unavailable")
        return json.dumps(str(folder)).encode()

    if icon_error:

        def failed_icon(*args):
            raise RuntimeError("fixture icon unavailable")

        monkeypatch.setattr(installer, "set_family_folder_icon", failed_icon)
    monkeypatch.setattr(installer, "run", locate_runtime_family)
    monkeypatch.setattr(
        installer, "report", lambda kind, label, **kwargs: reports.append((kind, label, kwargs))
    )
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    installer.activate(args, release)

    assert observed == [False]
    assert config.read_bytes() == original_config
    assert folder.is_dir() is (not resolver_error)
    assert any(kind == "note" for kind, _, _ in reports) is (resolver_error or icon_error)
    if not resolver_error:
        assert (
            "ok",
            "KiraBridge-Ordner im Familienverzeichnis",
            {"detail": "~/" + str(folder.relative_to(home))},
        ) in reports


@pytest.mark.parametrize("interrupted_path", ["launcher", "plist"])
def test_persisted_checkpoint_rolls_back_after_partial_core_switch(
    installer, tmp_path, monkeypatch, interrupted_path
):
    """A fresh rollback invocation can recover after either definition was replaced."""
    prefix = tmp_path / "install"
    prefix.mkdir(mode=0o700)
    state = tmp_path / "empty-state"
    state.mkdir()
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(state)))
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    old_launcher = (
        "#!/bin/sh\nexec old-python -m kirabridge.cli --config " + str(config) + ' "$@"\n'
    ).encode()
    launcher.write_bytes(old_launcher)
    plist = tmp_path / "service.plist"
    old_plist = plistlib.dumps(
        {
            "Label": installer.LABEL,
            "ProgramArguments": [
                "old-python",
                "-m",
                "kirabridge.cli",
                "--config",
                str(config),
                "serve",
                "--transport",
                "http",
            ],
        }
    )
    plist.write_bytes(old_plist)
    release = prefix / "releases/new"
    release.mkdir(parents=True)
    (release / "release.json").write_text(json.dumps({"version": "0.6.0", "commit": "a" * 40}))
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
        full_access=True,
    )
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"version": "0.5.2"})
    monkeypatch.setattr(installer, "wait_health", lambda *a, **kw: None)
    monkeypatch.setattr(installer, "require_visible_terminal", lambda *a: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda *a: None)
    monkeypatch.setattr(installer, "validate_launcher_owner", lambda *a: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *a: None)
    monkeypatch.setattr(installer, "idle_guard", lambda *a, **_: contextlib.nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda *a: None)
    monkeypatch.setattr(installer, "start_service", lambda *a: None)
    monkeypatch.setattr(installer, "_restart_owned_tunnel", lambda *a: None)
    monkeypatch.setattr(installer, "report", lambda *a, **kw: None)
    monkeypatch.setattr(installer, "report_summary", lambda *a, **kw: None)

    real_atomic = installer.atomic
    target = launcher if interrupted_path == "launcher" else plist

    def interrupt_after_replace(path, data, mode=0o600, *, exact_mode=False):
        real_atomic(path, data, mode, exact_mode=exact_mode)
        if Path(path) == target:
            raise KeyboardInterrupt("simulated process interruption")

    monkeypatch.setattr(installer, "atomic", interrupt_after_replace)
    with pytest.raises(KeyboardInterrupt, match="simulated process interruption"):
        installer.activate(args, release)

    current = prefix / "current.json"
    checkpoint = json.loads(current.read_text())
    backup = Path(checkpoint["backup"])
    assert (backup / "transaction.json").is_file()
    assert (backup / "launcher.before").read_bytes() == old_launcher
    assert (backup / "service.before.plist").read_bytes() == old_plist
    assert checkpoint["launcher"] == str(launcher)
    assert checkpoint["plist"] == str(plist)
    # The fixture has no bridge.sqlite3, so the test cannot copy production state.
    assert not (backup / "bridge.before.sqlite3").exists()

    monkeypatch.setattr(installer, "atomic", real_atomic)
    # Simulate the next installer process by re-reading the persisted checkpoint.
    assert json.loads(current.read_text()) == checkpoint
    installer.rollback(args)
    assert launcher.read_bytes() == old_launcher
    assert plist.read_bytes() == old_plist
    assert not current.exists()


def test_command_timeout_is_bounded_and_does_not_leave_parent_running(installer):
    import subprocess
    import sys

    with pytest.raises(subprocess.TimeoutExpired):
        installer.run([sys.executable, "-c", "import time;time.sleep(20)"], timeout=0.05)


def test_launchctl_bootstrap_retries_transient_failure(installer, monkeypatch, tmp_path):
    from subprocess import CompletedProcess

    calls = []
    sleeps = []

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        code = 5 if len(calls) < 3 else 0
        return CompletedProcess(argv, code, stdout="", stderr="Input/output error" if code else "")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    monkeypatch.setattr(installer.time, "sleep", sleeps.append)
    installer.start_service(SimpleNamespace(service="launchd", plist=tmp_path / "test.plist"))
    assert calls == []  # Nonexistent definition must not bootstrap

    (tmp_path / "test.plist").write_text("placeholder")
    installer.start_service(SimpleNamespace(service="launchd", plist=tmp_path / "test.plist"))
    assert len(calls) == 3
    assert sleeps == [1, 1]


def test_launchctl_bootstrap_errors_are_bounded(installer, monkeypatch, tmp_path):
    from subprocess import CompletedProcess

    path = tmp_path / "test.plist"
    path.write_text("placeholder")
    attempts = []
    monkeypatch.setattr(installer.time, "sleep", lambda n: None)

    def transient(argv, **kwargs):
        attempts.append(argv)
        return CompletedProcess(argv, 5, stdout="", stderr="Input/output error")

    monkeypatch.setattr(installer.subprocess, "run", transient)
    with pytest.raises(RuntimeError, match=r"bootstrap failed \(5\)"):
        installer.start_service(SimpleNamespace(service="launchd", plist=path))
    assert len(attempts) == 30

    attempts.clear()

    def permanent(argv, **kwargs):
        attempts.append(argv)
        return CompletedProcess(argv, 13, stdout="", stderr="Not permitted")

    monkeypatch.setattr(installer.subprocess, "run", permanent)
    with pytest.raises(RuntimeError, match="Not permitted"):
        installer.start_service(SimpleNamespace(service="launchd", plist=path))
    assert len(attempts) == 1


def test_foreign_launcher_refused_before_fresh_config_is_created(installer, tmp_path):
    launcher = tmp_path / "kirabridge"
    launcher.write_text('#!/bin/sh\necho "foreign service"\n')
    config = tmp_path / "config/config.toml"
    args = SimpleNamespace(
        launcher=launcher, config=config, prefix=tmp_path / "install", service="none"
    )
    with pytest.raises(RuntimeError, match="Unrecognized existing launcher"):
        installer.activate(args, tmp_path / "missing-release")
    assert launcher.read_text() == '#!/bin/sh\necho "foreign service"\n'
    assert not config.exists()


def test_bundle_tampering_fails_before_runtime_preparation(installer, tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "payload").mkdir()
    (bundle / "payload/uv.lock").write_text("tampered")
    (bundle / "release.json").write_text(
        json.dumps(
            {
                "version": "0.8.0rc15",
                "commit": "a" * 40,
                "files": {"payload/uv.lock": "0" * 64},
            }
        )
    )
    prefix = tmp_path / "installation"
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        installer.prepare_bundle(SimpleNamespace(bundle=bundle, prefix=prefix))
    assert not prefix.exists()


def test_unsafe_destination_rejected_without_permission_changes(installer, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("preserve")
    path.chmod(0o644)
    with pytest.raises(RuntimeError, match="Unsafe ownership/permissions"):
        installer.validate_destination(path, private=True)
    assert path.stat().st_mode & 0o777 == 0o644
    assert path.read_text() == "preserve"


def test_loaded_foreign_plist_is_never_stopped(installer, monkeypatch, tmp_path):
    from subprocess import CompletedProcess

    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda argv, **kw: CompletedProcess(
            argv, 0, stdout="service = {\n path = /foreign/service.plist\n}", stderr=""
        ),
    )
    with pytest.raises(RuntimeError, match="another plist"):
        installer.loaded(SimpleNamespace(service="launchd", plist=tmp_path / "ours.plist"))


def test_guided_setup_can_prepare_without_writing_launcher(monkeypatch, tmp_path):
    from kirabridge.local_runtime import setup

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    result = setup(str(tmp_path / "project"), install_wrapper=False)
    assert Path(result["config"]).exists()
    assert not (tmp_path / ".local/bin/kirabridge").exists()


def test_guided_service_supports_the_recorded_launcher(monkeypatch, tmp_path):
    from subprocess import CompletedProcess

    from kirabridge.local_runtime import install_service

    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr("kirabridge.local_runtime.sys.platform", "darwin")
    monkeypatch.setattr(
        "kirabridge.local_runtime.subprocess.run", lambda argv, **kw: CompletedProcess(argv, 0)
    )
    launcher = str(tmp_path / "bin/kirabridge")
    result = install_service(tmp_path / "config.toml", command=launcher)
    definition = plistlib.loads(Path(result["plist"]).read_bytes())
    assert definition["ProgramArguments"] == [launcher, "serve", "--transport", "http"]
    assert definition["ProcessType"] == "Standard"
    assert definition["RunAtLoad"] and definition["KeepAlive"] == {"SuccessfulExit": False}


@pytest.mark.parametrize("language", ["en", "de"])
def test_activate_and_rollback_release_sqlite_before_bootstrap(
    installer, monkeypatch, tmp_path, capsys, language
):
    import sqlite3

    prefix = tmp_path / "install"
    prefix.mkdir(mode=0o700)
    state = tmp_path / "data"
    state.mkdir()
    database = state / "bridge.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("create table preserved(value text)")
    config = tmp_path / "config.toml"
    config.write_text("data_dir = " + json.dumps(str(state)))
    release = tmp_path / "runtime"
    release.mkdir()
    (release / "release.json").write_text(json.dumps({"version": "0.8.0rc15", "commit": "a" * 40}))
    args = SimpleNamespace(
        language=language,
        prefix=prefix,
        config=config,
        launcher=tmp_path / "bin/kirabridge",
        plist=tmp_path / "service.plist",
        service="launchd",
        full_access=False,
    )
    monkeypatch.setattr(installer, "loaded", lambda args: True)
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"version": "0.8.0rc14"})
    monkeypatch.setattr(
        installer, "wait_health", lambda *a, **kw: {"version": "0.8.0rc15", "runtime": {"pid": 1}}
    )
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    tunnel_restarts = []
    monkeypatch.setattr(
        installer, "_restart_owned_tunnel", lambda agents: tunnel_restarts.append(agents)
    )
    writes = []

    def bootstrap(args):
        # Models the outgoing daemon's final write needed before launchd can replace it.
        with sqlite3.connect(database, timeout=0) as db:
            db.execute("insert into preserved values ('shutdown completed')")
        writes.append("bootstrap")

    monkeypatch.setattr(installer, "start_service", bootstrap)
    installer.activate(args, release)
    assert tunnel_restarts == [args.plist.parent]
    installer.rollback(args)
    assert tunnel_restarts == [args.plist.parent, args.plist.parent]
    summary = capsys.readouterr().err
    assert ("is installed" if language == "en" else "ist installiert") in summary
    assert (
        "Previous version restored" if language == "en" else "Vorherige Version wiederhergestellt"
    ) in summary
    assert writes == ["bootstrap", "bootstrap"]
    with sqlite3.connect(database) as db:
        assert db.execute("select count(*) from preserved").fetchone()[0] == 2


@pytest.mark.parametrize("language", ["en", "de"])
@pytest.mark.parametrize("cancelled", [True, False])
def test_installer_localized_exit(installer, monkeypatch, capsys, language, cancelled):
    def fail():
        if cancelled:
            raise KeyboardInterrupt
        raise RuntimeError("test")

    monkeypatch.setattr(installer, "_main", fail)
    monkeypatch.setattr(installer, "ERROR_LANGUAGE", language)
    assert installer.main() == (130 if cancelled else 1)
    expected = ("Cancelled", "ERROR") if language == "en" else ("ABGEBROCHEN", "FEHLER")
    assert capsys.readouterr().err.startswith(expected[0 if cancelled else 1])


def test_rollback_retains_core_checkpoint_until_tunnel_restart_succeeds(
    installer, monkeypatch, tmp_path
):
    from contextlib import nullcontext

    prefix = tmp_path / "install"
    backup = prefix / "backups/b1"
    backup.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text("")
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    launcher.write_text("new launcher")
    plist = tmp_path / "service.plist"
    plist.write_text("new plist")
    (backup / "launcher.before").write_text("old launcher")
    (backup / "service.before.plist").write_text("old plist")
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
    )
    active = {
        "backup": str(backup),
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "installed_wrapper_sha256": installer.sha(launcher),
        "installed_plist_sha256": installer.sha(plist),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": False,
        "previous": None,
        "aux_services": [],
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    tunnel_results = iter(["Neustart fehlgeschlagen", None])
    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(installer, "_restart_owned_tunnel", lambda agents: next(tunnel_results))
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    installer.rollback(args)

    checkpoint = json.loads(current.read_text())
    assert checkpoint["rollback_core_restored"] is True
    assert checkpoint["restored_installed_wrapper_sha256"] == installer.sha(launcher)
    assert checkpoint["restored_installed_plist_sha256"] == installer.sha(plist)
    assert launcher.read_text() == "old launcher"
    assert plist.read_text() == "old plist"

    installer.rollback(args)

    assert not current.exists()


def test_rollback_corrects_active_identity_even_when_tunnel_restart_fails(
    installer, monkeypatch, tmp_path
):
    """current.json must report the version actually running (core already
    restored), not the failed target, even while aux/tunnel recovery is
    still pending and the transaction stays open for a later retry."""
    from contextlib import nullcontext

    prefix = tmp_path / "install"
    backup = prefix / "backups/b1"
    backup.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text("")
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    launcher.write_text("new launcher")
    plist = tmp_path / "service.plist"
    plist.write_text("new plist")
    (backup / "launcher.before").write_text("old launcher")
    (backup / "service.before.plist").write_text("old plist")
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
    )
    previous = {
        "version": "0.8.0rc81",
        "commit": "aaaa",
        "source_commit": "aaaa",
        "lock_sha256": "old-lock",
        "native_app_required": False,
        "native_apps_required": True,
        "native_apps": {"kiros": {"source_commit": "aaaa", "path": "native/KirOS.app"}},
        "release": str(prefix / "releases/0.8.0rc81-aaaa"),
    }
    active = {
        "version": "0.8.0rc83",
        "commit": "bbbb",
        "source_commit": "bbbb",
        "lock_sha256": "new-lock",
        "native_app_required": False,
        "native_apps_required": True,
        "native_apps": {"kiros": {"source_commit": "bbbb", "path": "native/KirOS.app"}},
        "release": str(prefix / "releases/0.8.0rc83-bbbb"),
        "backup": str(backup),
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "installed_wrapper_sha256": installer.sha(launcher),
        "installed_plist_sha256": installer.sha(plist),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": False,
        "previous": previous,
        "aux_services": [],
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(
        installer, "_restart_owned_tunnel", lambda agents: "Neustart fehlgeschlagen"
    )
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    installer.rollback(args)

    # Core files really are the old version.
    assert launcher.read_text() == "old launcher"
    assert plist.read_text() == "old plist"

    checkpoint = json.loads(current.read_text())
    # Identity fields must match what is actually running, not the failed target.
    assert checkpoint["version"] == "0.8.0rc81"
    assert checkpoint["commit"] == "aaaa"
    assert checkpoint["release"] == previous["release"]
    # Bookkeeping needed for a later retry of the still-pending tunnel restore
    # must survive untouched.
    assert checkpoint["rollback_core_restored"] is True
    assert checkpoint["backup"] == str(backup)
    assert checkpoint["previous"] == previous


def test_rollback_walks_nested_chain_past_failed_intermediate_targets(
    installer, monkeypatch, tmp_path
):
    """When today's failed install is itself on top of other failed
    installs, the immediate "previous" link can be another target that
    never actually ran. current.json must settle on the identity that
    matches the core files really restored, walking past every link
    already marked rollback_core_restored (meaning its own core was
    already redirected further back at an earlier run), not just one
    step."""
    from contextlib import nullcontext

    prefix = tmp_path / "install"
    backup = prefix / "backups/b1"
    backup.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text("")
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    launcher.write_text("new launcher")
    plist = tmp_path / "service.plist"
    plist.write_text("new plist")
    (backup / "launcher.before").write_text("old launcher")
    (backup / "service.before.plist").write_text("old plist")
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
    )
    # The actually-running release, three "previous" links down, never
    # itself rolled back.
    genuinely_running = {
        "version": "0.8.0rc81",
        "commit": "adacba",
        "source_commit": "adacba",
        "lock_sha256": "rc81-lock",
        "native_app_required": False,
        "release": str(prefix / "releases/0.8.0rc81-adacba"),
    }
    # Two failed intermediate targets, each already corrected onto the one
    # below it by an earlier rollback run (rollback_core_restored=True),
    # but still carrying their OWN (wrong) version identity.
    intermediate_2 = {
        "version": "0.8.0rc83",
        "commit": "98e4e6",
        "rollback_core_restored": True,
        "release": str(prefix / "releases/0.8.0rc83-98e4e6"),
        "previous": genuinely_running,
    }
    intermediate_1 = {
        "version": "0.8.0rc83",
        "commit": "1b9a7d",
        "rollback_core_restored": True,
        "release": str(prefix / "releases/0.8.0rc83-1b9a7d"),
        "previous": intermediate_2,
    }
    active = {
        "version": "0.8.0rc83",
        "commit": "741d15",
        "source_commit": "741d15",
        "lock_sha256": "new-lock",
        "native_app_required": False,
        "release": str(prefix / "releases/0.8.0rc83-741d15"),
        "backup": str(backup),
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "installed_wrapper_sha256": installer.sha(launcher),
        "installed_plist_sha256": installer.sha(plist),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": False,
        "previous": intermediate_1,
        "aux_services": [],
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(
        installer, "_restart_owned_tunnel", lambda agents: "Neustart fehlgeschlagen"
    )
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    installer.rollback(args)

    checkpoint = json.loads(current.read_text())
    # Identity must land on the release three links down, not the
    # immediate (also failed) previous target.
    assert checkpoint["version"] == "0.8.0rc81"
    assert checkpoint["commit"] == "adacba"
    assert checkpoint["release"] == genuinely_running["release"]


def test_rollback_corrects_identity_when_readiness_check_raises(installer, monkeypatch, tmp_path):
    """A readiness check that raises (TimeoutExpired/RuntimeError from
    wait_health) instead of failing gracefully must not skip the identity
    correction: the core (launcher/plist) is already restored by that
    point, so current.json must be fixed up before the error is
    re-raised to the caller."""
    from contextlib import nullcontext

    prefix = tmp_path / "install"
    backup = prefix / "backups/b1"
    backup.mkdir(parents=True)
    config = tmp_path / "config.toml"
    config.write_text("")
    launcher = tmp_path / "bin/kirabridge"
    launcher.parent.mkdir()
    launcher.write_text("new launcher")
    plist = tmp_path / "service.plist"
    plist.write_text("new plist")
    (backup / "launcher.before").write_text("old launcher")
    (backup / "service.before.plist").write_text("old plist")
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=launcher,
        plist=plist,
        service="launchd",
    )
    previous = {
        "version": "0.8.0rc81",
        "commit": "aaaa",
        "source_commit": "aaaa",
        "lock_sha256": "old-lock",
        "native_app_required": False,
        "native_apps_required": True,
        "native_apps": {"kiros": {"source_commit": "aaaa", "path": "native/KirOS.app"}},
        "release": str(prefix / "releases/0.8.0rc81-aaaa"),
    }
    active = {
        "version": "0.8.0rc83",
        "commit": "bbbb",
        "source_commit": "bbbb",
        "lock_sha256": "new-lock",
        "native_app_required": False,
        "native_apps_required": True,
        "native_apps": {"kiros": {"source_commit": "bbbb", "path": "native/KirOS.app"}},
        "release": str(prefix / "releases/0.8.0rc83-bbbb"),
        "backup": str(backup),
        "config": str(config),
        "launcher": str(launcher),
        "plist": str(plist),
        "service": "launchd",
        "installed_wrapper_sha256": installer.sha(launcher),
        "installed_plist_sha256": installer.sha(plist),
        "had_wrapper": True,
        "had_plist": True,
        "was_loaded": True,
        "previous_version": "0.8.0rc81",
        "previous": previous,
        "aux_services": [],
    }
    current = prefix / "current.json"
    installer.jwrite(current, active)
    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "require_queue_compatibility", lambda *args: None)
    monkeypatch.setattr(installer, "idle_guard", lambda config, **_: nullcontext())
    monkeypatch.setattr(installer, "stop_service", lambda args: None)
    monkeypatch.setattr(installer, "start_service", lambda args: None)
    monkeypatch.setattr(installer, "loaded", lambda args: False)
    monkeypatch.setattr(installer, "_restart_owned_tunnel", lambda agents: None)
    monkeypatch.setattr(installer, "restore_aux_services", lambda active, current: True)

    def _boom(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="kirabridge status", timeout=30)

    monkeypatch.setattr(installer, "wait_health", _boom)
    monkeypatch.setattr(installer, "report", lambda *args, **kwargs: None)
    monkeypatch.setattr(installer, "report_summary", lambda *args, **kwargs: None)

    with pytest.raises(RuntimeError) as excinfo:
        installer.rollback(args)

    assert isinstance(excinfo.value.__cause__, subprocess.TimeoutExpired)

    # Core files really are the old (previous) version.
    assert launcher.read_text() == "old launcher"
    assert plist.read_text() == "old plist"

    checkpoint = json.loads(current.read_text())
    # Identity must match what is actually running even though the
    # readiness check raised instead of failing gracefully.
    assert checkpoint["version"] == "0.8.0rc81"
    assert checkpoint["commit"] == "aaaa"
    assert checkpoint["release"] == previous["release"]
    assert checkpoint["native_apps"] == previous["native_apps"]
    assert checkpoint["rollback_core_restored"] is True


def test_queue_holds_block_unsafe_downgrade_before_service_switch(
    installer, bridge, config, tmp_path, monkeypatch
):
    policy_path = tmp_path / "config.toml"
    policy_path.write_text("data_dir = " + json.dumps(str(config.state_path)))
    bridge.store.db.execute(
        "INSERT INTO queue_holds VALUES('messages','one','local',1,'withdrawn')"
    )

    def unsupported(*args, **kwargs):
        raise RuntimeError("old runtime has no queue module")

    monkeypatch.setattr(installer, "run", unsupported)
    with pytest.raises(RuntimeError, match="QUEUE COMPATIBILITY"):
        installer.require_queue_compatibility(policy_path, tmp_path / "old-release")
    assert bridge.store.db.execute("SELECT count(*) FROM queue_holds").fetchone()[0] == 1
    monkeypatch.setattr(installer, "run", lambda *args, **kwargs: b"")
    installer.require_queue_compatibility(policy_path, tmp_path / "queue-aware-release")


def test_launchctl_bootstrap_waits_for_delayed_job_removal(installer, monkeypatch, tmp_path):
    from subprocess import CompletedProcess

    path = tmp_path / "service.plist"
    path.write_text("placeholder")
    elapsed = [0.0]
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(kwargs["timeout"])
        code = 5 if elapsed[0] < 8 else 0
        return CompletedProcess(argv, code, stdout="", stderr="Input/output error" if code else "")

    monkeypatch.setattr(installer.subprocess, "run", fake_run)
    monkeypatch.setattr(installer.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(
        installer.time, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
    )
    installer.start_service(SimpleNamespace(service="launchd", plist=path))
    assert elapsed[0] == 8 and len(calls) == 9
    assert all(0 < value <= 20 for value in calls)


@pytest.mark.parametrize("timeout_failure", [False, True], ids=["slow-eio", "command-timeout"])
def test_launchctl_bootstrap_command_runtime_consumes_deadline(
    installer, monkeypatch, tmp_path, timeout_failure
):
    from subprocess import CompletedProcess, TimeoutExpired

    path = tmp_path / "service.plist"
    path.write_text("placeholder")
    elapsed, attempts = [0.0], []

    def slow_run(argv, **kwargs):
        attempts.append((elapsed[0], kwargs["timeout"]))
        elapsed[0] += kwargs["timeout"]
        if timeout_failure:
            raise TimeoutExpired(argv, kwargs["timeout"])
        return CompletedProcess(argv, 5, stdout="", stderr="Input/output error")

    monkeypatch.setattr(installer.subprocess, "run", slow_run)
    monkeypatch.setattr(installer.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(
        installer.time, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
    )
    expected_error = TimeoutExpired if timeout_failure else RuntimeError
    with pytest.raises(expected_error) as failure:
        installer.start_service(SimpleNamespace(service="launchd", plist=path))
    if not timeout_failure:
        # The final message must carry launchctl's last error, not only "did not settle".
        assert "did not settle within 30 seconds" in str(failure.value)
        assert "last error: Input/output error" in str(failure.value)
    assert attempts == ([(0.0, 20)] if timeout_failure else [(0.0, 20), (21.0, 9.0)])
    assert elapsed[0] == (20 if timeout_failure else 30)
    assert all(start < 30 and 0 < budget <= min(20, 30 - start) for start, budget in attempts)


@pytest.mark.parametrize("lingers", [False, True], ids=["unloads-after-drain", "never-unloads"])
def test_stop_service_waits_until_launchd_drops_the_label(
    installer, monkeypatch, tmp_path, lingers
):
    """bootout may return while the old process drains; bootstrap would then hit EALREADY."""
    path = tmp_path / "service.plist"
    path.write_text("placeholder")
    elapsed, state = [0.0], {"polls": 0, "bootout": 0}

    def fake_loaded(args):
        state["polls"] += 1
        # polls: 1 = initial check in stop_service, then one per second after bootout
        return True if lingers else state["polls"] <= 6

    monkeypatch.setattr(installer, "loaded", fake_loaded)
    monkeypatch.setattr(
        installer, "run", lambda argv, **kwargs: state.__setitem__("bootout", state["bootout"] + 1)
    )
    monkeypatch.setattr(installer.time, "monotonic", lambda: elapsed[0])
    monkeypatch.setattr(
        installer.time, "sleep", lambda seconds: elapsed.__setitem__(0, elapsed[0] + seconds)
    )
    args = SimpleNamespace(service="launchd", plist=path)
    if lingers:
        with pytest.raises(RuntimeError, match="90 seconds after bootout"):
            installer.stop_service(args)
        assert elapsed[0] >= 90
    else:
        installer.stop_service(args)
        assert elapsed[0] == 5  # polled once per second until the label was gone
    assert state["bootout"] == 1


def test_status_lines_fall_back_to_plain_text_without_presenter(installer, capsys, monkeypatch):
    monkeypatch.setattr(installer, "PRESENTER", None)
    monkeypatch.setattr(installer.Path, "home", classmethod(lambda cls: Path("/Users/example")))
    installer.report("phase", "Paket prüfen")
    installer.report("ok", "Rückweg gesichert", detail=installer.short("/Users/example/b/1"))
    installer.report_summary("KiraBridge 1.0 ist installiert", [("Quellstand", "abc")])
    assert capsys.readouterr().err == (
        "== Paket prüfen\n"
        "OK Rückweg gesichert (~/b/1)\n"
        "KiraBridge 1.0 ist installiert\n   Quellstand: abc\n"
    )
    assert installer.short("/Users/examplefoo/x") == "/Users/examplefoo/x"


def test_final_check_is_compact_and_never_fails_the_installation(installer, capsys, monkeypatch):
    monkeypatch.setattr(installer, "PRESENTER", None)
    live = {
        "sections": [
            {
                "title": "KiraBridge",
                "items": [
                    {"status": "ok", "label": "Dienst läuft", "detail": "", "hint": ""},
                    {"status": "info", "label": "Version", "detail": "1.0", "hint": ""},
                ],
            },
            {
                "title": "Dienste",
                "items": [
                    {
                        "status": "warn",
                        "label": "Antwortzustellung",
                        "detail": "aus",
                        "hint": "Start",
                    }
                ],
            },
        ]
    }
    calls = []

    def fake_cli(release, config, *argv, timeout=30):
        calls.append(argv)
        return {"live": live}

    monkeypatch.setattr(installer, "cli", fake_cli)
    installer.final_check(SimpleNamespace(config="c"), "r")
    assert calls == [("doctor", "--live", "--json")]
    assert capsys.readouterr().err == (
        "== Abschlussprüfung\n"
        "OK KiraBridge (1 Prüfungen in Ordnung)\n"
        "!! Dienste: Antwortzustellung (aus)\n   -> Start\n"
    )

    def broken(*args, **kwargs):
        raise RuntimeError("daemon unreachable")

    monkeypatch.setattr(installer, "cli", broken)
    installer.final_check(SimpleNamespace(config="c"), "r")
    assert "-- Abschlussprüfung nicht möglich (daemon unreachable)" in capsys.readouterr().err


def test_final_check_leaves_login_approval_hints_to_doctor(installer, monkeypatch):
    from kirabridge import doctor_view
    from kirabridge.install_ui import SetupUI

    labels = ("com.kirabridge.bridge", "com.kirabridge.chatgpt")
    section = doctor_view.login_section(dict.fromkeys(labels, "requires_approval"))
    live = {"sections": [section], "counts": {"warn": 2}}
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"live": live})
    log = io.StringIO()
    monkeypatch.setattr(installer, "PRESENTER", SetupUI("de", log))
    installer.final_check(SimpleNamespace(config="c"), "r")
    assert "Abschlussprüfung" in log.getvalue()
    assert "Autostart" not in log.getvalue()
    assert not any(label in log.getvalue() for label in labels)

    diagnostic = io.StringIO()
    doctor_view.render(live, SetupUI("de", diagnostic))
    assert diagnostic.getvalue().count("Autostart braucht Freigabe") == 2
    assert all(f"! {label}" in diagnostic.getvalue() for label in labels)


def test_final_check_keeps_other_warnings_and_failures(installer, capsys, monkeypatch):
    from kirabridge import doctor_view

    section = doctor_view.login_section({"Bridge": "requires_approval", "Tunnel": "unknown"})
    detail = "Autostart braucht Freigabe"
    section["items"].append(doctor_view.item("fail", "Start", detail, "Fehler prüfen"))
    other = {"title": "Dienste", "items": [doctor_view.item("warn", "Agent", detail)]}
    live = {"sections": [section, other]}
    monkeypatch.setattr(installer, "cli", lambda *a, **kw: {"live": live})
    monkeypatch.setattr(installer, "PRESENTER", None)
    installer.final_check(SimpleNamespace(config="c"), "r")
    assert capsys.readouterr().err == (
        "== Abschlussprüfung\n"
        "!! macOS · Autostart: Tunnel (Autostart nicht prüfbar)\n"
        "XX macOS · Autostart: Start (Autostart braucht Freigabe)\n   -> Fehler prüfen\n"
        "!! Dienste: Agent (Autostart braucht Freigabe)\n"
    )


def test_isolated_final_check_never_reads_hostwide_doctor(installer, capsys, monkeypatch):
    def unexpected_call(*args, **kwargs):
        pytest.fail("The isolated service already passed its exact readiness check")

    monkeypatch.setattr(installer, "cli", unexpected_call)
    installer.final_check(
        SimpleNamespace(config="c", test_label="com.kirabridge.test.isolated"), "r"
    )
    assert "Hostweite Prüfungen beim isolierten Dienst ausgelassen" in capsys.readouterr().err


def _evidence_linked_job(installer, monkeypatch, tmp_path, *, extra_active=False):
    config, task_id = _idle_guard_fixture(tmp_path)
    db = sqlite3.connect(tmp_path / "state" / "bridge.sqlite3")
    db.execute("ALTER TABLE message_jobs ADD COLUMN evidence TEXT NOT NULL DEFAULT '{}'")
    db.execute(
        "INSERT INTO message_jobs VALUES('job-msg','queued',?)",
        (json.dumps({"observation": {"handoff_id": "h-ev", "message_id": "other-msg"}}),),
    )
    db.execute("INSERT INTO visible_handoffs VALUES('h-ev','other-msg','unknown')")
    if extra_active:
        db.execute("INSERT INTO visible_handoffs VALUES('h-2','other-msg','sent')")
    db.commit()
    db.close()
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    return config


def test_job_linked_to_unknown_handoff_only_via_evidence_is_not_busy(
    installer, monkeypatch, tmp_path
):
    config = _evidence_linked_job(installer, monkeypatch, tmp_path)
    lines = []
    monkeypatch.setattr(installer, "report", lambda kind, msg, **kw: lines.append((kind, msg)))
    with installer.idle_guard(config):
        pass
    assert any(k == "warn" and "job-msg" in m for k, m in lines)


def test_evidence_linked_unknown_handoff_with_active_sibling_is_busy(
    installer, monkeypatch, tmp_path
):
    config = _evidence_linked_job(installer, monkeypatch, tmp_path, extra_active=True)
    with pytest.raises(RuntimeError, match="BUSY"):
        with installer.idle_guard(config):
            pytest.fail("must block")


def _retry_job(installer, monkeypatch, tmp_path, *, deadline_offset, attempted=False):
    config, task_id = _idle_guard_fixture(tmp_path)
    db = sqlite3.connect(tmp_path / "state" / "bridge.sqlite3")
    db.execute("ALTER TABLE message_jobs ADD COLUMN evidence TEXT NOT NULL DEFAULT '{}'")
    evidence = {
        "phase": "receiver_connect",
        "terminal_input_attempted": attempted,
        "waiting_for_receiver": True,
        "receiver_retry": {"deadline": time.time() + deadline_offset},
    }
    db.execute("INSERT INTO message_jobs VALUES('retry-job','queued',?)", (json.dumps(evidence),))
    db.commit()
    db.close()
    _authorize_current_terminal_task(installer, monkeypatch, task_id)
    return config


def test_expired_receiver_retry_without_input_is_reported_not_busy(
    installer, monkeypatch, tmp_path
):
    config = _retry_job(installer, monkeypatch, tmp_path, deadline_offset=-60)
    lines = []
    monkeypatch.setattr(installer, "report", lambda kind, msg, **kw: lines.append((kind, msg)))
    with installer.idle_guard(config):
        pass
    assert any(k == "warn" and "retry-job" in m for k, m in lines)


@pytest.mark.parametrize(("offset", "attempted"), [(300, False), (-60, True)])
def test_open_retry_or_attempted_input_is_still_busy(
    installer, monkeypatch, tmp_path, offset, attempted
):
    config = _retry_job(
        installer, monkeypatch, tmp_path, deadline_offset=offset, attempted=attempted
    )
    with pytest.raises(RuntimeError, match="BUSY"):
        with installer.idle_guard(config):
            pytest.fail("must block")


def test_prune_install_history_keeps_five_backups_and_used_releases(installer, tmp_path):
    prefix = tmp_path / "install"
    names = [f"2026112{d}-100000-{d:08x}" for d in range(1, 9)]
    for name in names:
        (prefix / "backups" / name).mkdir(parents=True)
        (prefix / "backups" / name / "bridge.before.sqlite3").write_text("db")
    (prefix / "backups" / "manual-note").mkdir()
    releases = []
    for index in range(6):
        path = prefix / "releases" / f"0.8-{index}"
        path.mkdir(parents=True)
        os.utime(path, (index + 1, index + 1))
        releases.append(path)
    agents = tmp_path / "agents"
    agents.mkdir()
    plist = agents / "com.kirabridge.bridge.plist"
    launcher = tmp_path / "kira"
    plist.write_text("x")
    launcher.write_text("x")
    (agents / "com.kirabridge.relay.plist").write_text(str(releases[0]))
    installer.AUX_PREFIX = "com.kirabridge."
    args = SimpleNamespace(prefix=prefix, plist=plist, launcher=launcher)
    # Active backup is the oldest name; it must survive, plus the four newest others.
    record = {
        "backup": str(prefix / "backups" / names[0]),
        "release": str(releases[1]),
        "previous": {"release": str(releases[2])},
    }
    result = installer.prune_install_history(args, record)
    left = sorted(p.name for p in (prefix / "backups").iterdir())
    assert left == sorted([names[0], *names[-4:], "manual-note"])
    assert result["backups"] == 3
    assert sorted(p.name for p in (prefix / "releases").iterdir()) == [
        "0.8-0",  # referenced by a service definition
        "0.8-1",  # current
        "0.8-2",  # previous (rollback)
        "0.8-5",  # newest spare
    ]


def test_prune_preserves_release_with_running_versioned_kirOS_app(installer, monkeypatch, tmp_path):
    prefix = tmp_path / "install"
    releases = [prefix / "releases" / f"0.8-{index}" for index in range(6)]
    for index, path in enumerate(releases):
        path.mkdir(parents=True)
        os.utime(path, (index + 1, index + 1))
    kirOS_app = releases[0] / "native/KirOS.app"
    kirOS_app.mkdir(parents=True)
    agents = tmp_path / "agents"
    agents.mkdir()
    args = SimpleNamespace(
        prefix=prefix,
        plist=agents / "com.kirabridge.bridge.plist",
        launcher=tmp_path / "kirabridge",
    )
    desktop = SimpleNamespace(
        app_processes=lambda app, executable: (
            [{"pid": 123, "started": "Sun Dec  6 00:00:00 2026"}]
            if app == kirOS_app and executable == "KirOS"
            else []
        )
    )
    monkeypatch.setattr(installer, "desktop_module", lambda _args: desktop)
    current = {"release": str(releases[1]), "previous": {"release": str(releases[2])}}

    installer.prune_install_history(args, current)

    assert kirOS_app.is_dir()
    assert sorted(path.name for path in (prefix / "releases").iterdir()) == [
        "0.8-0",
        "0.8-1",
        "0.8-2",
        "0.8-5",
    ]


@pytest.mark.parametrize("profile_kind", ["custom", "opaque", "dynamic", "symlink"])
def test_prune_keeps_tunnel_profile_and_rollback_sender_releases(installer, tmp_path, profile_kind):
    prefix = tmp_path / "install"
    releases = [prefix / "releases" / f"0.8.0rc{n}-{n:012x}" for n in range(6)]
    for index, path in enumerate(releases):
        path.mkdir(parents=True)
        os.utime(path, (index + 1, index + 1))
    config = tmp_path / "config/bridge.toml"
    profile = config.parent / installer.TUNNEL_PROFILE
    profile.parent.mkdir(parents=True)
    installer.atomic(profile, b"unparsed YAML-style profile\n")
    if profile_kind in {"custom", "dynamic"}:
        command = (
            f"/bin/python '{releases[0]}/source/operator tool.py' --custom"
            if profile_kind == "custom"
            else '/bin/python "${KIRA_RELEASE}/source/operator.py"'
        )
        installer.jwrite(profile, {"mcp": {"commands": [{"channel": "main", "command": command}]}})
    elif profile_kind == "symlink":
        target = tmp_path / "user-config"
        profile.rename(target)
        profile.symlink_to(target)
    args = SimpleNamespace(
        prefix=prefix,
        config=config,
        launcher=tmp_path / "launcher",
        plist=tmp_path / "bridge.plist",
    )
    record = {
        "release": str(releases[1]),
        "previous": {"release": str(releases[2])},
        "desktop": {"services": [{"tunnel_profile": {"rollback_release": str(releases[3])}}]},
    }
    before = profile.read_bytes()
    assert installer.prune_install_history(args, record)["releases"] == (profile_kind == "custom")
    assert profile.read_bytes() == before
    assert all(
        p.is_dir() for p in (releases[0], releases[1], releases[2], releases[3], releases[5])
    )


def test_db_backup_only_when_schema_version_changes(installer, tmp_path, monkeypatch):
    db = tmp_path / "bridge.sqlite3"
    with sqlite3.connect(db) as conn:
        conn.execute("PRAGMA user_version=2")
    monkeypatch.setattr(installer, "python", lambda release: "python")
    monkeypatch.setattr(installer, "run", lambda *a, **k: b"2\n")
    assert installer.db_backup_needed(db, object()) is False
    monkeypatch.setattr(installer, "run", lambda *a, **k: b"3\n")
    assert installer.db_backup_needed(db, object()) is True

    def unknown(*a, **k):
        raise RuntimeError("probe failed")

    monkeypatch.setattr(installer, "run", unknown)
    assert installer.db_backup_needed(db, object()) is True


def test_diagnostic_schema_rollback_checks_live_version(installer, tmp_path, monkeypatch):
    db = tmp_path / "bridge.sqlite3"
    with sqlite3.connect(db) as connection:
        connection.execute("PRAGMA user_version=2")
        connection.execute("CREATE TABLE original_work (id TEXT)")
    monkeypatch.setattr(installer, "_release_db_schema", lambda release: release)
    assert installer.db_backup_needed(db, 3)
    # A failed switch before the v3 commit can still restart the previous release.
    with sqlite3.connect(db) as connection:
        installer.require_diagnostic_compatibility(connection, 2)
        connection.execute("PRAGMA user_version=3")
        connection.execute("INSERT INTO original_work VALUES ('new-work')")
    assert not installer.db_backup_needed(db, 3)
    with sqlite3.connect(db) as connection:
        installer.require_diagnostic_compatibility(connection, 3)

    config = tmp_path / "config.toml"
    config.write_text(f"data_dir = {json.dumps(str(tmp_path))}\n")
    launcher, plist = tmp_path / "launcher", tmp_path / "service.plist"
    launcher.write_text("current schema-3 launcher")
    args = SimpleNamespace(
        prefix=tmp_path, config=config, launcher=launcher, plist=plist, service="none"
    )
    journal = tmp_path / "current.json"
    installer.jwrite(
        journal,
        {
            "config": str(config),
            "launcher": str(launcher),
            "plist": str(plist),
            "service": "none",
            "backup": str(tmp_path / "backup"),
            "was_loaded": True,
            "had_wrapper": True,
            "had_plist": False,
            "previous": {"release": str(tmp_path / "old-release")},
        },
    )
    original_journal = journal.read_bytes()
    monkeypatch.setattr(installer, "_release_db_schema", lambda release: 2)
    monkeypatch.setattr(installer, "require_visible_terminal", lambda args: None)
    monkeypatch.setattr(installer, "validate_service_owner", lambda args: None)
    monkeypatch.setattr(installer, "stop_service", lambda args: pytest.fail("service was stopped"))
    with pytest.raises(RuntimeError, match="DIAGNOSTIC ARCHIVE COMPATIBILITY"):
        installer.rollback(args)
    assert launcher.read_text() == "current schema-3 launcher"
    assert journal.read_bytes() == original_journal
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT id FROM original_work").fetchall() == [("new-work",)]


def test_receipt_history_stays_within_native_reader_budget(installer, tmp_path):
    record = None
    for i in range(100):
        record = {
            "commit": str(i),
            "previous": record,
            "files": {str(n): "a" * 64 for n in range(250)},
        }
    assert len(json.dumps(record, indent=2)) > 4 * 1024 * 1024
    for name in ("current.json", "transaction.json"):
        path = tmp_path / name
        installer.jwrite(path, record)
        assert path.stat().st_size < 4 * 1024 * 1024
        assert json.loads(path.read_text()) == record
