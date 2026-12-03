"""Opt-in macOS acceptance with a new Terminal window and a loopback-only model fixture."""

from __future__ import annotations

import argparse
import asyncio
import errno
import fcntl
import hashlib
import json
import os
import pty
import select
import shlex
import signal
import struct
import sys
import tempfile
import termios
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

from kirabridge import workplan_claude, workplan_grok, workplan_qwen
from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import (
    AgentConfig,
    Config,
    PrincipalConfig,
    VisibleTerminalBinding,
)
from kirabridge.bridge_core.models import digest
from kirabridge.session_identity import issue
from kirabridge.session_manager import process_is
from kirabridge.workplan_loop import CONTINUATION_TEXT

START = "Run this isolated Workplan acceptance fixture."
PENDING = "Native fixture.\nAuftrag nicht abgearbeitet"
DONE = "Native fixture.\nAuftrag erledigt"
EVENTS = ("UserPromptSubmit", "Stop", "StopFailure", "Notification")
GROK_TITLE = "KiraBridge Workplan fixture"
RECORDER = """import json, sys, time
from pathlib import Path
value = json.load(sys.stdin)
value["_received_at"] = time.time()
with Path(sys.argv[1]).open("a", encoding="utf-8") as output:
    output.write(json.dumps(value) + "\\n")
"""


def model_peer(agent):
    calls = []
    release = [threading.Event(), threading.Event()]

    class ModelPeer(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.write_response(
                "application/json",
                json.dumps({"data": [{"id": "fixture-model", "object": "model"}]}),
            )

        def do_POST(self):
            length = int(self.headers["Content-Length"])
            if not 0 < length <= 2_000_000:
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(length))
            model = request.get("model")
            last_user = next(
                (
                    message.get("content")
                    for message in reversed(request.get("messages", []))
                    if message.get("role") == "user"
                ),
                None,
            )
            if isinstance(last_user, list):
                last_user = " ".join(
                    part["text"]
                    for part in last_user
                    if isinstance(part, dict) and isinstance(part.get("text"), str)
                )
            text = last_user if isinstance(last_user, str) else ""
            intended = (
                "continuation"
                if CONTINUATION_TEXT in text
                else ("initial" if START in text else "other")
            )
            calls.append({"model": model, "path": self.path, "intended_turn": intended})
            if len(calls) > 2:
                self.send_error(400)
                return
            ordinal = len(calls)
            if not release[ordinal - 1].wait(15):
                self.send_error(504)
                return
            answer = PENDING if ordinal == 1 else DONE
            if agent == "claude" and self.path.startswith("/v1/messages"):
                self.write_response("text/event-stream", claude_response(model, answer, len(calls)))
            elif (
                agent in {"qwen", "grok"}
                and self.path == "/v1/chat/completions"
                and model == "fixture-model"
            ):
                self.write_response(
                    "text/event-stream", chat_completions_response(answer, len(calls))
                )
            else:
                self.send_error(400)

        def write_response(self, content_type, response):
            body = response.encode()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", 0), ModelPeer), calls, release


def claude_response(model, answer, ordinal):
    usage = {"input_tokens": 3, "output_tokens": 7}
    message = {
        "id": f"msg_fixture_{ordinal}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": usage,
    }
    events = [
        ("message_start", {"message": message}),
        ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
        ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": answer}}),
        ("content_block_stop", {"index": 0}),
        (
            "message_delta",
            {"delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": usage},
        ),
        ("message_stop", {}),
    ]
    return "".join(
        f"event: {event}\ndata: {json.dumps({'type': event, **value})}\n\n"
        for event, value in events
    )


def chat_completions_response(answer, ordinal):
    output = []
    for delta, reason in (({"role": "assistant"}, None), ({"content": answer}, None), ({}, "stop")):
        record = {
            "id": f"chatcmpl-fixture-{ordinal}",
            "object": "chat.completion.chunk",
            "model": "fixture-model",
            "created": int(time.time()),
            "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
        }
        output.append(f"data: {json.dumps(record)}\n\n")
    return "".join(output) + "data: [DONE]\n\n"


@contextmanager
def private_pty(command, cwd):
    """Run a bounded diagnostic PTY without creating a Terminal.app window."""
    pid, descriptor = pty.fork()
    if pid == 0:
        try:
            os.chdir(cwd)
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 110, 0, 0))
            os.execv(command[0], command)
        finally:
            os._exit(127)
    try:
        yield descriptor
    finally:
        os.close(descriptor)
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        os.waitpid(pid, 0)


def read_pty(descriptor, marker, *, timeout=10):
    deadline = time.monotonic() + timeout
    output = bytearray()
    while marker not in output and time.monotonic() < deadline and len(output) < 1_000_000:
        if not select.select([descriptor], [], [], 0.1)[0]:
            continue
        try:
            chunk = os.read(descriptor, 65536)
        except OSError as exc:
            if exc.errno != errno.EIO:
                raise
            break
        if not chunk:
            break
        output.extend(chunk)
        if b"\x1b[6n" in chunk:
            os.write(descriptor, b"\x1b[1;1R")
    if marker not in output:
        raise RuntimeError("The private Grok PTY did not acknowledge its expected fixture step")


def seed_grok_title(launch, project, native_session, grok_home, log):
    """Pin the private title with the native command before any model prompt."""
    with private_pty([*launch, "--session-id", native_session], project) as descriptor:
        read_pty(descriptor, b"fixture-model")
        os.write(descriptor, f"/rename {GROK_TITLE}\r".encode())
        read_pty(descriptor, f'Session renamed to "{GROK_TITLE}"'.encode())
        os.write(descriptor, b"/quit\r")
    if hook_events(log):
        raise RuntimeError("Grok title preparation unexpectedly fired a work hook")
    roots = list((grok_home / "sessions").glob(f"*/{native_session}/summary.json"))
    if len(roots) != 1 or json.loads(roots[0].read_text()).get("title_is_manual") is not True:
        raise RuntimeError("Grok did not persist the private manual title")


def install_grok_fixture(home, env, settings, endpoint, recorder, log):
    grok_home = home / ".grok"
    hook_dir = grok_home / "hooks"
    hook_dir.mkdir(parents=True, mode=0o700)
    env.update(GROK_HOME=str(grok_home), GROK_FIXTURE_KEY="local-fixture")
    (grok_home / "config.toml").write_text(
        "[ui]\nprompt_suggestions = false\n"
        "[features]\ntitle_refresh = false\nturn_summary = false\n"
        "[model_providers.fixture]\n"
        f'base_url = "{endpoint}/v1"\n'
        'env_key = "GROK_FIXTURE_KEY"\napi_backend = "chat_completions"\n'
        '[model.fixture-model]\nmodel = "fixture-model"\n'
        'name = "fixture-model"\nmodel_provider = "fixture"\ncontext_window = 128000\n'
    )
    native_hook = {
        "type": "command",
        "command": sys.executable,
        "args": [str(recorder), str(log)],
    }
    settings["hooks"] = {
        name: [
            {
                **({"matcher": "idle_prompt"} if name == "Notification" else {}),
                "hooks": [native_hook],
            }
        ]
        for name in workplan_grok.HOOK_EVENTS
    }
    return grok_home, hook_dir / "workplan.json"


def private_launch(agent, executable, root, port, native_session):
    home = root / "home"
    project = root / "project"
    home.mkdir(mode=0o700)
    project.mkdir(mode=0o700)
    recorder = root / "record.py"
    recorder.write_text(RECORDER)
    log = root / "hooks.jsonl"
    hook = {"type": "command", "command": shlex.join([sys.executable, str(recorder), str(log)])}
    settings = {
        "hooks": {
            name: [
                {
                    **({"matcher": "^idle_prompt$"} if name == "Notification" else {}),
                    "hooks": [hook],
                }
            ]
            for name in EVENTS
        }
    }
    endpoint = f"http://127.0.0.1:{port}"
    env = {
        "HOME": str(home),
        "PATH": "/usr/bin:/bin",
        "TERM": "xterm-256color",
        "LANG": "en_US.UTF-8",
        "TMPDIR": str(root),
        "NO_PROXY": "127.0.0.1,localhost",
    }
    if agent == "claude":
        settings.update(preferredNotifChannel="terminal_bell")
        private = home / ".claude.json"
        private.write_text(
            json.dumps(
                {
                    "hasCompletedOnboarding": True,
                    "numStartups": 10,
                    "installMethod": "native",
                    "autoUpdates": False,
                    "projects": {
                        str(project): {
                            "hasTrustDialogAccepted": True,
                            "hasCompletedProjectOnboarding": True,
                        }
                    },
                }
            )
        )
        location = home / "settings.json"
        env.update(
            CLAUDE_CONFIG_DIR=str(home),
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
            DISABLE_AUTOUPDATER="1",
            CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION="false",
            ANTHROPIC_BASE_URL=endpoint,
            ANTHROPIC_AUTH_TOKEN="local-fixture",
        )
        args = [
            "--model",
            "sonnet",
            "--effort",
            "low",
            "--settings",
            str(location),
            "--session-id",
            native_session,
            START,
        ]
    elif agent == "grok":
        grok_home, location = install_grok_fixture(home, env, settings, endpoint, recorder, log)
        args = ["--model", "fixture-model", "--trust", "--no-auto-update"]
    else:
        settings.update(
            telemetry={"enabled": False},
            memory={"enableManagedAutoMemory": False},
            ui={"enableFollowupSuggestions": False},
            general={"enableAutoUpdate": False, "enableAutoUpdateNotification": False},
            security={"folderTrust": {"enabled": False}},
        )
        location = home / "settings.json"
        system = root / "qwen-system.json"
        system.write_text("{}")
        env.update(
            QWEN_HOME=str(home),
            QWEN_CODE_SYSTEM_SETTINGS_PATH=str(system),
            QWEN_CODE_SYSTEM_DEFAULTS_PATH=str(system),
            QWEN_CODE_HOOK_APPROVALS_PATH=str(home / "hookApprovals.json"),
            QWEN_CODE_TRUSTED_FOLDERS_PATH=str(home / "trustedFolders.json"),
            QWEN_CODE_MODELS_DEV="0",
        )
        args = [
            "--auth-type",
            "openai",
            "--openai-api-key",
            "local-fixture",
            "--openai-base-url",
            endpoint + "/v1",
            "--model",
            "fixture-model",
            "--session-id",
            native_session,
            "--advisor",
            "off",
            "-i",
            START,
        ]
    if agent != "grok":
        location.write_text(json.dumps(settings))
    original_home = json.dumps(str(Path.home().resolve()))
    sandbox = (
        f"(version 1) (allow default) (deny file-write* (subpath {original_home})) "
        '(deny network-outbound) (allow network-outbound (remote tcp "localhost:*"))'
    )
    if agent == "grok":
        sandbox = (
            f"(version 1) (allow default) (deny file-write* (subpath {original_home})) "
            '(deny network-outbound (remote ip "*:*")) '
            f'(allow network-outbound (remote ip "localhost:{port}"))'
        )
    launch_executable = executable
    if agent == "grok":
        # macOS ps uses the launch name. The Workplan gate independently checks
        # the kernel's canonical image path against the pinned installed binary.
        launch_executable = root / "grok"
        launch_executable.symlink_to(executable)
    launch = [
        "/usr/bin/env",
        "-i",
        *(f"{name}={value}" for name, value in env.items()),
        "/usr/bin/sandbox-exec",
        "-p",
        sandbox,
        str(launch_executable),
        *args,
    ]
    if agent == "grok":
        seed_grok_title(launch, project, native_session, grok_home, log)
        location.write_text(json.dumps(settings))
        launch += ["--resume", native_session, START]
    script = root / "run.sh"
    gate = root / "start-authorized"
    script.write_text(
        "cd "
        + shlex.quote(str(project))
        + " || exit 1\n"
        + "n=0\n"
        + f"until [ -f {shlex.quote(str(gate))} ]; do\n"
        + '  [ "$n" -lt 400 ] || exit 1\n'
        + "  n=$((n + 1))\n"
        + "  /bin/sleep .1\n"
        + "done\nexec "
        + shlex.join(launch)
        + "\n"
    )
    script.chmod(0o700)
    return shlex.join(["/bin/sh", str(script)]), log, project


def hook_events(log):
    if not log.is_file():
        return []
    raw = log.read_bytes()
    if not raw.endswith(b"\n"):
        return []
    return [json.loads(line) for line in raw.splitlines()]


async def receive_hook(log, event, ordinal, *, idle=False):
    async with asyncio.timeout(90 if idle else 15):
        while True:
            events = hook_events(log)
            if any(row.get("hook_event_name") == "StopFailure" for row in events):
                raise RuntimeError("The isolated model fixture failed")
            matches = [
                row
                for row in events
                if row.get("hook_event_name") == event
                and (not idle or row.get("notification_type") == "idle_prompt")
            ]
            if len(matches) >= ordinal:
                return matches[ordinal - 1]
            await asyncio.sleep(0.15)


async def owned_row(terminal, opened, initial_ttys, initial_windows, agent=None):
    if opened["tty"] in initial_ttys or opened["window_id"] in initial_windows:
        raise RuntimeError("Fixture receipt conflicts with a pre-existing window or TTY")
    async with asyncio.timeout(15):
        while True:  # noqa: ASYNC110 -- wait for exact owned CLI process discovery
            rows = await terminal.catalog()
            exact = [
                row
                for row in rows
                if row["tty"] == opened["tty"] and row["window_id"] == opened["window_id"]
            ]
            if not terminal.last_catalog_incomplete and len(exact) == 1:
                row = exact[0]
                if row["tab_count"] != 1 or row["identity_ambiguous"]:
                    raise RuntimeError("Owned Terminal fixture no longer has a unique surface")
                if agent is None:
                    return row, None
                processes = [item for item in row["processes"] if process_is(item, agent)]
                if len(processes) == 1:
                    return row, processes[0]
            await asyncio.sleep(0.15)


def fixture_owner(root, source, storage):
    sys.path.insert(0, str(source))
    from threaddesk.api.service import ThreadService
    from threaddesk.services.commands.model import workspace_identity
    from threaddesk.storage.json_store import JsonStore
    from threaddesk.storage.sqlite_store import SQLiteStore

    if not Path(sys.modules["threaddesk"].__file__).resolve().is_relative_to(source):
        raise RuntimeError("ThreadDesk fixture source does not match the selected checkout")
    workspace = root / "board"
    workspace.mkdir(mode=0o700)
    store_type = {"json": JsonStore, "sqlite": SQLiteStore}[storage]
    owner_store = store_type(workspace)
    service = ThreadService(store=owner_store)
    board = service.create("Isolated macOS Workplan acceptance")

    def append_status(context, state):
        service.append_whiteboard(
            board.id,
            actor="Fixture",
            actor_type="human",
            entry_type="note",
            content="Isolated native Workplan status",
            metadata={
                "workplan_loop": {
                    **{key: context[key] for key in ("thread_id", "session_id", "turn_id")},
                    "version": 1,
                    "state": state,
                }
            },
        )

    return workspace, workspace_identity(owner_store), board.id, append_status


async def acceptance_turn(module, hooks, assign, log, ordinal, state, release, append_status):
    start = await receive_hook(log, "UserPromptSubmit", ordinal)
    prompt_id = start.get("promptId", start.get("prompt_id"))
    binding = assign()
    payload = module.hook_payload(json.dumps(start).encode())
    hooks.accept(binding, payload, received_at=start["_received_at"])
    context = (
        hooks.context(binding) if module is workplan_grok else hooks.context(binding, prompt_id)
    )
    append_status(context, state)
    release[ordinal - 1].set()
    stop = await receive_hook(log, "Stop", ordinal)
    hooks.accept(
        binding, module.hook_payload(json.dumps(stop).encode()), received_at=stop["_received_at"]
    )
    idle = await receive_hook(log, "Notification", ordinal, idle=True)
    idle_payload = module.hook_payload(json.dumps(idle).encode())
    turn = hooks.accept(binding, idle_payload, received_at=idle["_received_at"])
    if turn is None or turn.prompt_id != prompt_id:
        raise RuntimeError("Native fixture hooks did not establish the same completed prompt")
    proof = idle["_received_at"] if module is workplan_claude else idle_payload
    return turn, proof


async def accept(agent, executable, owner_source, owner_python, owner_server, owner_storage):
    server, calls, release = model_peer(agent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="kb-visible-workplan-") as raw:
            root = Path(raw).resolve()
            session = str(uuid4())
            command, log, project = private_launch(
                agent, executable, root, server.server_port, session
            )
            if calls:
                raise RuntimeError("The fixture made a model request before the owned launch")
            workspace, workspace_id, board_id, append_status = fixture_owner(
                root, owner_source, owner_storage
            )
            target = "local" if agent == "claude" else agent
            policy = PrincipalConfig(
                capabilities=[
                    "session.inspect",
                    "session.input",
                    "terminal.execute",
                    "agent.execute",
                    "threaddesk.read",
                ],
                roots=[str(project)],
                agents=[agent],
                approval_mode="automatic",
                permission_level="full",
            )
            kind = {"claude": "claude_acp", "grok": "grok_acp", "qwen": "qwen_acp"}[agent]
            config = Config(
                data_dir=str(root / "bridge"),
                principals={"local": policy},
                agents={agent: AgentConfig(kind=kind, executable=str(executable))},
            )
            config.threaddesk.enabled = True
            config.threaddesk.storage = owner_storage
            config.threaddesk.dynamic_read_proxy = True
            config.threaddesk.workspace = str(workspace)
            if owner_server is not None:
                config.threaddesk.command = str(owner_server)
                config.threaddesk.args = ["--mcp"]
            else:
                config.threaddesk.command = str(owner_python)
                config.threaddesk.source_root = str(owner_source)
                config.threaddesk.args = ["-m", "threaddesk.ui.mcp_stdio"]
            bridge = Bridge(config)
            terminal = bridge.sessions.terminal_app
            module = {"claude": workplan_claude, "grok": workplan_grok, "qwen": workplan_qwen}[
                agent
            ]
            hooks = getattr(bridge.workplan_loop, f"{agent}_hooks")
            try:
                await bridge.threaddesk.connect()
                baseline = await terminal.catalog()
                if terminal.last_catalog_incomplete:
                    raise RuntimeError("Baseline Terminal catalogue is incomplete")
                initial_ttys = {row["tty"] for row in baseline}
                inventory = await terminal.window_inventory()
                initial_windows = {row["window_id"] for row in inventory["windows"]}
                hooks.set_enabled(True)

                async def created(receipt):
                    print(
                        json.dumps(
                            {
                                "event": "fixture_window_created",
                                "agent": agent,
                                "fixture": root.name,
                                "window_id": receipt.get("window_id"),
                                "tty": receipt.get("tty"),
                                "creation_bound": receipt.get("creation_bound"),
                            }
                        ),
                        flush=True,
                    )

                opened = await terminal.open(command, on_created=created)
                waiting, _ = await owned_row(terminal, opened, initial_ttys, initial_windows)
                shell_identity = await terminal.process_identity(
                    waiting["expected_pid"], detailed=True
                )
                await terminal.verify_opened(opened)
                fd = os.open(root / "start-authorized", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                os.close(fd)
                row, process = await owned_row(
                    terminal, opened, initial_ttys, initial_windows, agent
                )
                identities = {
                    pid: await terminal.process_identity(pid, detailed=True)
                    for pid in (row["expected_pid"], process["pid"])
                }
                if (
                    row["expected_pid"] != waiting["expected_pid"]
                    or identities[row["expected_pid"]] != shell_identity
                ):
                    raise RuntimeError("The isolated login shell changed during native startup")
                pane = row["pane_id"]
                print(
                    json.dumps(
                        {
                            "event": "owned_fixture_cli",
                            "agent": agent,
                            "pane_id": pane,
                            "shell_pid": row["expected_pid"],
                            "agent_pid": process["pid"],
                        }
                    ),
                    flush=True,
                )
                start = await receive_hook(log, "UserPromptSubmit", 1)
                if start.get("sessionId", start.get("session_id")) != session or start.get(
                    "cwd"
                ) != str(project):
                    raise RuntimeError("Native hook is outside the private fixture session")
                async with asyncio.timeout(5):
                    while len(calls) == 0:  # noqa: ASYNC110 -- wait for fixture model traffic
                        await asyncio.sleep(0.05)
                if len(calls) != 1:
                    raise RuntimeError("Fixture session changed before its one continuation")
                transcript_path = start.get("transcriptPath", start.get("transcript_path"))
                if not transcript_path:
                    raise RuntimeError("The initial hook did not prove its native transcript")
                transcript = Path(transcript_path).resolve(strict=True)
                if not transcript.is_relative_to(root / "home"):
                    raise RuntimeError("Native transcript is outside the private fixture home")
                visible = VisibleTerminalBinding(
                    pane_id=pane,
                    expected_pid=row["expected_pid"],
                    agent_pid=process["pid"],
                    ready_pattern="Type your request" if agent == "qwen" else "❯",
                    busy_pattern="",
                )
                config.visible_handoffs.bindings[target] = visible
                generations = bridge.visible_handoffs.fresh_pair(visible)
                if not generations:
                    raise RuntimeError("Cannot prove the fixture process generation")
                bridge.visible_handoffs._store_generation(
                    target, visible, generations, "exact_match_bootstrap"
                )
                host_session, _ = issue(bridge.store, "local", agent)
                scope_type = {
                    "claude": workplan_claude.ClaudeWorkplanScope,
                    "grok": workplan_grok.GrokWorkplanBinding,
                    "qwen": workplan_qwen.QwenWorkplanScope,
                }[agent]
                workspace_fields = (
                    {"cwd": str(project), "executable": str(executable)}
                    if agent == "grok"
                    else {"workspace": str(project)}
                )
                scope = scope_type(
                    **workspace_fields,
                    principal="local",
                    host_session=host_session,
                    native_session=session,
                    transcript_path=str(transcript),
                    pane_id=pane,
                    expected_pid=visible.expected_pid,
                    agent_pid=visible.agent_pid,
                    generation=digest(generations),
                    model=calls[0]["model"],
                    whiteboard_id=board_id,
                    threaddesk_workspace=str(workspace),
                    threaddesk_workspace_id=workspace_id,
                )
                setattr(config.workplan_loop, agent, scope)

                def assign():
                    return module.resolve_binding(bridge, "local", host_session)

                first, proof = await acceptance_turn(
                    module, hooks, assign, log, 1, "open", release, append_status
                )
                if first.final_text != PENDING:
                    raise RuntimeError("Unexpected first native final answer")
                outcome = await hooks.finish_idle(bridge, first, proof, assign)
                if not outcome or outcome.get("return_sent") is not True:
                    raise RuntimeError("The native continuation Return was not established")
                second, proof = await acceptance_turn(
                    module, hooks, assign, log, 2, "completed", release, append_status
                )
                if second.final_text != DONE:
                    raise RuntimeError("Unexpected second native final answer")
                if await hooks.finish_idle(bridge, second, proof, assign) is not None:
                    raise RuntimeError("The completed turn still requested input")
                submitted = [
                    value.get("prompt")
                    for value in hook_events(log)
                    if value.get("hook_event_name") == "UserPromptSubmit"
                ]
                decisions = [
                    value[0]
                    for value in bridge.store.db.execute(
                        "SELECT state FROM workplan_decisions ORDER BY created"
                    )
                ]
                queue_count = bridge.store.db.execute(
                    "SELECT COUNT(*) FROM message_jobs"
                ).fetchone()[0]
                print(
                    json.dumps(
                        {
                            "event": "final_invariant",
                            "agent": agent,
                            "prompt_count": len(submitted),
                            "exact_expected_prompts": submitted == [START, CONTINUATION_TEXT],
                            "prompt_flags": [
                                value in (START, CONTINUATION_TEXT) for value in submitted
                            ],
                            "provider_count": len(calls),
                            "provider_calls": calls,
                            "decisions": decisions,
                            "queue_count": queue_count,
                        }
                    ),
                    flush=True,
                )
                if (
                    submitted != [START, CONTINUATION_TEXT]
                    or len(calls) != 2
                    or decisions != ["sent", "completed"]
                ):
                    raise RuntimeError("Fixture did not observe exactly one confirmed continuation")
                if queue_count:
                    raise RuntimeError("Fixture unexpectedly queued an input")
                print(
                    json.dumps(
                        {
                            "agent": agent,
                            "native_idle": True,
                            "pastes": 1,
                            "returns": 1,
                            "follow_ups": 1,
                            "provider": "loopback-fixture",
                            "continuation_verified": True,
                        }
                    ),
                    flush=True,
                )
                if (
                    await terminal.process_identity(process["pid"], detailed=True)
                    != identities[process["pid"]]
                    or await terminal.process_identity(row["expected_pid"], detailed=True)
                    != identities[row["expected_pid"]]
                ):
                    raise RuntimeError("Fixture process identity changed; no cleanup attempted")
                os.kill(process["pid"], signal.SIGTERM)
                async with asyncio.timeout(7):
                    while True:  # noqa: ASYNC110 -- wait for this own fixture shell to become idle
                        rows = await terminal.catalog()
                        exact = [entry for entry in rows if entry["pane_id"] == pane]
                        if (
                            not terminal.last_catalog_incomplete
                            and len(exact) == 1
                            and exact[0]["expected_pid"] == row["expected_pid"]
                            and exact[0]["busy"] is False
                        ):
                            break
                        await asyncio.sleep(0.2)
                if (
                    await terminal.process_identity(row["expected_pid"], detailed=True)
                    != identities[row["expected_pid"]]
                ):
                    raise RuntimeError("Fixture shell changed; no close attempted")
                result = await terminal.close_tab(pane)
                if result.get("closed") is not True:
                    print(
                        json.dumps(
                            {
                                "event": "fixture_close_unconfirmed",
                                "pane_id": pane,
                                "result": result,
                            }
                        ),
                        flush=True,
                    )
                    raise RuntimeError("The exact fixture window could not be safely closed")
                print(
                    json.dumps({"event": "fixture_closed", "pane_id": pane, "passed": True}),
                    flush=True,
                )
            finally:
                await bridge.threaddesk.close()
                bridge.store.close()
    finally:
        server.shutdown()
        server.server_close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("claude", "grok", "qwen"), required=True)
    parser.add_argument("--executable", type=Path, required=True)
    parser.add_argument("--open-owned-terminal", action="store_true")
    parser.add_argument("--threaddesk-source", type=Path, required=True)
    parser.add_argument("--threaddesk-storage", choices=("json", "sqlite"), default="sqlite")
    owner = parser.add_mutually_exclusive_group(required=True)
    owner.add_argument("--threaddesk-python", type=Path)
    owner.add_argument("--threaddesk-server", type=Path)
    args = parser.parse_args()
    if not args.open_owned_terminal or sys.platform != "darwin":
        parser.error("Use --open-owned-terminal only in a coordinated macOS test session")
    if not args.executable.is_absolute() or not os.access(args.executable, os.X_OK):
        parser.error("Provide the absolute path to the installed CLI executable")
    source = args.threaddesk_source.resolve(strict=True)
    python = args.threaddesk_python.absolute() if args.threaddesk_python else None
    server = args.threaddesk_server.resolve(strict=True) if args.threaddesk_server else None
    if not source.is_dir() or not os.access(python or server, os.X_OK):
        parser.error("Provide the ThreadDesk source directory and owner executable")
    executable = args.executable.resolve(strict=True)
    if args.agent == "grok":
        python_version = f"python{sys.version_info.major}.{sys.version_info.minor}"
        installed = Path(sys.executable).absolute().parent.parent / "lib" / python_version
        if not Path(workplan_grok.__file__).resolve().is_relative_to(installed / "site-packages"):
            parser.error("Use the installed KiraBridge release's Python to test Grok")
        if server is None:
            parser.error("Use --threaddesk-server to test Grok with the installed ThreadDesk owner")
        with executable.open("rb") as binary:
            binary_sha = hashlib.file_digest(binary, "sha256").hexdigest()
        if binary_sha != workplan_grok._REVIEWED_BINARY:
            parser.error("Grok Build does not match the reviewed 1.0.94 Intel binary")
    lock = Path(f"/private/tmp/kirabridge-workplan-visible-{os.getuid()}.lock")
    descriptor = os.open(lock, os.O_CREAT | os.O_NOFOLLOW | os.O_RDWR, 0o600)
    with os.fdopen(descriptor, "r+") as live_test:
        try:
            fcntl.flock(live_test, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("A visible Workplan fixture is already running")
        asyncio.run(accept(args.agent, executable, source, python, server, args.threaddesk_storage))


if __name__ == "__main__":
    main()
