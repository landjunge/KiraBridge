#!/usr/bin/env python3
"""Exercise native OpenCode 1.4.4 and the installed KiraBridge adapter in private local fixtures."""

import argparse
import base64
import http.server
import json
import os
import pathlib
import queue
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from types import SimpleNamespace

from kirabridge import workplan_opencode
from kirabridge.workplan_opencode_service import require_listener

MODEL = "fixture"
PROVIDER = "workplan-fixture"
TEXT = "Local synthetic proof.\nAuftrag nicht abgearbeitet"
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--opencode", type=pathlib.Path, default=shutil.which("opencode"))
parser.add_argument("--tmux", type=pathlib.Path, default=shutil.which("tmux"))
parser.add_argument(
    "--threaddesk-server",
    type=pathlib.Path,
    help="Exercise Bridge Workplan with this packaged Owner",
)
parser.add_argument(
    "--threaddesk-storage",
    choices=("json", "sqlite"),
    default="sqlite",
    help="Backend of the private Board used by --threaddesk-server (default: sqlite)",
)
parser.add_argument("--evidence", type=pathlib.Path, help="Create a new sanitized JSON receipt")
options = parser.parse_args()
if sys.platform != "darwin" or not options.opencode or not options.tmux:
    raise SystemExit("Native acceptance requires macOS, OpenCode 1.4.4, and tmux")


class Stub(http.server.BaseHTTPRequestHandler):
    calls = []
    before_reply = None

    def log_message(self, *_):
        pass

    def do_POST(self):
        value = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.calls.append([self.path, value.get("model")])
        if callback := type(self).before_reply:
            callback(len(self.calls))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta, reason in (
            ({"role": "assistant"}, None),
            ({"content": TEXT}, None),
            ({}, "stop"),
        ):
            data = {
                "id": "chatcmpl-fixture",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": MODEL,
                "choices": [{"index": 0, "delta": delta, "finish_reason": reason}],
            }
            self.wfile.write(("data: " + json.dumps(data) + "\n\n").encode())
            self.wfile.flush()
        self.wfile.write(b"data: [DONE]\n\n")


async def exercise_bridge(root, project, base, server_pid, tui_pid, sid, scopefile, get, send):
    """Use the actual Bridge and packaged SQLite Owner on the fixture's native channel."""
    import asyncio

    from kirabridge.bridge_core.bridge import Bridge
    from kirabridge.bridge_core.config import Config
    from kirabridge.bridge_core.models import BridgeError, digest
    from kirabridge.session_identity import issue, verify
    from kirabridge.threaddesk_dynamic import read_workplan_status
    from kirabridge.workplan_opencode_service import OpenCodeWorkplanScope, backend_generation

    workspace = root / "threaddesk"
    workspace.mkdir(mode=0o700)
    os.environ["KB_ACCEPT_OPENCODE_USERNAME"] = "opencode"
    os.environ["KB_ACCEPT_OPENCODE_PASSWORD"] = "synthetic-server-token"
    config = Config.model_validate(
        {
            "data_dir": str(root / "bridge"),
            "agents": {
                "opencode": {
                    "kind": "opencode_http",
                    "server_url": base,
                    "server_username_env": "KB_ACCEPT_OPENCODE_USERNAME",
                    "server_password_env": "KB_ACCEPT_OPENCODE_PASSWORD",
                    "model": f"{PROVIDER}/{MODEL}",
                }
            },
            "principals": {
                "fixture": {
                    "approval_mode": "automatic",
                    "agents": ["opencode"],
                    "capabilities": [
                        "session.inspect",
                        "session.input",
                        "terminal.execute",
                        "agent.execute",
                        "threaddesk.read",
                    ],
                }
            },
            "threaddesk": {
                "enabled": True,
                "command": str(options.threaddesk_server.resolve(strict=True)),
                "args": ["--mcp"],
                "workspace": str(workspace),
                "storage": options.threaddesk_storage,
                "dynamic_read_proxy": True,
            },
            "visible_handoffs": {
                "bindings": {
                    "opencode": {
                        "pane_id": "terminal:1:ttys001",
                        "expected_pid": tui_pid,
                        "agent_pid": tui_pid,
                        "ready_pattern": ".",
                    }
                }
            },
        }
    )
    bridge = Bridge(config)
    manager = bridge.threaddesk
    observer = bridge.workplan_loop.opencode
    principal = "fixture"
    host, credential = issue(bridge.store, principal, "opencode")
    neighbor, neighbor_key = issue(bridge.store, principal, "opencode")

    # The fixture has a private tmux pane instead of a Terminal.app window.
    # Generation comes from the actual fixture PID and is re-read each time.
    pair = (backend_generation(tui_pid), backend_generation(tui_pid))
    assert all(pair)
    bridge.visible_handoffs.fresh_pair = lambda _: (backend_generation(tui_pid),) * 2
    bridge.visible_handoffs.recorded_generations = lambda *_: pair

    async def owner(tool, args):
        wire = await manager.pool.call("threaddesk", tool, args)
        ok, value = manager.decode(wire, mutation=False)
        assert ok, value
        return value

    async def wait_until(callback):
        async with asyncio.timeout(10):
            while (value := callback()) is None:  # noqa: ASYNC110 — observe public fixture state
                await asyncio.sleep(0.025)
            return value

    try:
        await manager.connect()
        owner_id = (await owner("command_catalog", {"limit": 1}))["workspace_id"]
        board = (
            await owner(
                "td_whiteboard__create",
                {
                    "workspace_id": owner_id,
                    "operation_id": "accept-create",
                    "expected_revision": 0,
                    "arguments": {"title": "Private OpenCode acceptance"},
                },
            )
        )["result"]["thread"]
        scope = OpenCodeWorkplanScope(
            principal=principal,
            host_session=host,
            native_session=sid,
            workspace=str(project),
            profile="opencode",
            backend_pid=server_pid,
            backend_generation=backend_generation(server_pid),
            tui_generation=digest(pair),
            tui_scope=str(scopefile),
            whiteboard_id=board["id"],
            threaddesk_workspace=str(workspace),
            threaddesk_workspace_id=owner_id,
        )
        config.workplan_loop.opencode = scope
        receipt_ids = []
        loop = asyncio.get_running_loop()

        async def record_status(ordinal):
            await wait_until(lambda: observer.active_user)
            session = verify(bridge.store, principal, f"{host}:{credential}")
            actual = observer.context(principal, session)
            assert actual == {
                "whiteboard_id": board["id"],
                "thread_id": sid,
                "session_id": scope.session_id,
                "turn_id": scope.turn_id(observer.active_user),
            }
            try:
                other = verify(bridge.store, principal, f"{neighbor}:{neighbor_key}")
                observer.context(principal, other)
                raise AssertionError("Neighbor session matched")
            except BridgeError as error:
                assert error.code == "workplan_opencode_scope"
            metadata = {key: value for key, value in actual.items() if key != "whiteboard_id"}
            metadata.update(version=1, state="open" if ordinal == 1 else "blocked")
            result = (
                await owner(
                    "td_whiteboard__append",
                    {
                        "workspace_id": owner_id,
                        "operation_id": f"accept-status-{ordinal}",
                        "expected_revision": board["revision"],
                        "arguments": {
                            "id": board["id"],
                            "actor": "Private fixture",
                            "actor_type": "system",
                            "entry_type": "note",
                            "content": "Synthetic status",
                            "metadata": {"workplan_loop": metadata},
                        },
                    },
                )
            )["result"]
            board["revision"] += 1
            receipt_ids.append(result["entry"]["id"])
            resolved, _, _ = observer.resolve()
            direct = await read_workplan_status(
                bridge, principal, resolved, actual["turn_id"], backend=resolved._owner_backend
            )
            assert direct["backend"] == options.threaddesk_storage
            assert [entry["id"] for entry in direct["metadata_entries"]] == [receipt_ids[-1]]

        def publish(ordinal):
            asyncio.run_coroutine_threadsafe(record_status(ordinal), loop).result(12)

        Stub.before_reply = publish
        assert not observer.enabled
        await observer.start()
        assert observer.enabled
        await asyncio.to_thread(send)
        try:
            await wait_until(lambda: True if not observer.enabled else None)
        except TimeoutError:
            states = [
                row[0]
                for row in bridge.store.db.execute(
                    "SELECT state FROM workplan_decisions ORDER BY created"
                )
            ]
            messages = await asyncio.to_thread(get, f"/session/{sid}/message?limit=8")
            native = [
                (
                    row["info"]["role"],
                    row["info"].get("finish"),
                    [p.get("text") for p in row["parts"] if p["type"] == "text"],
                )
                for row in messages
            ]
            print("native_fixture_timeout", native)
            raise RuntimeError(
                f"Expected pause: {len(Stub.calls)} local model calls, "
                f"{len(receipt_ids)} Board statuses, durable states {states}"
            ) from None
        await observer.stop()
        assert not observer.enabled
        rows = list(
            bridge.store.db.execute("SELECT state FROM workplan_decisions ORDER BY created")
        )
        assert [row[0] for row in rows] == ["attempt_unknown", "paused"]
        assert len(set(receipt_ids)) == 2
        audit = bridge.store.db.execute(
            "SELECT metadata FROM audit WHERE kind IN ('workplan_loop.attempt_unknown', "
            "'workplan_loop.paused') ORDER BY seq"
        )
        assert [json.loads(row[0])["status_entry_id"] for row in audit] == receipt_ids
        await observer.start()
        assert observer.enabled
        await observer.stop()
        assert not observer.enabled
        messages = await asyncio.to_thread(get, f"/session/{sid}/message?limit=8")
        follows = [
            row
            for row in messages
            if row["info"]["role"] == "user" and row["parts"][0]["text"] == "Weitermachen"
        ]
        assert len(follows) == 1 and len(Stub.calls) == 2
        return {
            "native_version": "1.4.4",
            "bridge_workplan_scope": "Bridge, authenticated HostSession, exact native socket",
            "threaddesk_owner": "packaged server, temporary Board",
            "threaddesk_storage": options.threaddesk_storage,
            "native_positive_and_blocked": ["attempt_unknown", "paused"],
            "native_submit_count": len(follows),
            "off": True,
            "pane_observation": "private tmux PID generation in place of Terminal.app discovery",
            "kirabridge_source": str(pathlib.Path(workplan_opencode.__file__).resolve()),
        }
    finally:
        Stub.before_reply = None
        await observer.stop()
        await manager.close()


def emit(receipt):
    if options.evidence:
        with options.evidence.open("x") as out:
            json.dump(receipt, out, indent=2)
            out.write("\n")
    print(json.dumps(receipt))


with tempfile.TemporaryDirectory(prefix="kb-opencode-native-") as name:
    root = pathlib.Path(name).resolve()
    project = root / "project"
    project.mkdir()
    paths = {
        key: str(root / key)
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
    }
    for path in paths.values():
        pathlib.Path(path).mkdir()
    stub = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=stub.serve_forever, daemon=True).start()
    configuration = {
        "autoupdate": False,
        "model": f"{PROVIDER}/{MODEL}",
        "small_model": f"{PROVIDER}/{MODEL}",
        "provider": {
            PROVIDER: {
                "npm": "@ai-sdk/openai-compatible",
                "name": "Local synthetic fixture",
                "options": {
                    "baseURL": f"http://127.0.0.1:{stub.server_port}/v1",
                    "apiKey": "local-synthetic-key",
                },
                "models": {MODEL: {"name": "Fixture", "limit": {"context": 65536, "output": 4096}}},
            }
        },
        "enabled_providers": [PROVIDER],
        "permission": {"*": "deny"},
    }
    config = root / "fixture.json"
    config.write_text(json.dumps(configuration))
    tui_config = project / "tui-fixture.json"
    plugin = (
        pathlib.Path(workplan_opencode.__file__)
        .with_name("workplan_opencode_tui.mjs")
        .resolve(strict=True)
    )
    witness = root / "w.sock"
    scopefile = root / "scope.json"
    tui_config.write_text(json.dumps({"plugin": [plugin.as_uri()]}))
    env = {
        k: os.environ[k] for k in ("PATH", "USER", "LOGNAME", "LANG", "TMPDIR") if k in os.environ
    }
    env.update(
        paths,
        OPENCODE_CONFIG=str(config),
        OPENCODE_SERVER_PASSWORD="synthetic-server-token",
        OPENCODE_DISABLE_MODELS_DEV="1",
        OPENCODE_DISABLE_AUTOUPDATE="1",
        OPENCODE_TUI_CONFIG=str(tui_config),
        KIRABRIDGE_OPENCODE_WORKPLAN_SCOPE=str(scopefile),
    )
    profile = (
        "(version 1) (allow default) (deny file-write* (subpath "
        + json.dumps(str(pathlib.Path.home()))
        + ')) (deny network-outbound) (allow network-outbound (remote tcp "localhost:*"))'
    )
    command = [
        "/usr/bin/sandbox-exec",
        "-p",
        profile,
        str(options.opencode.resolve(strict=True)),
        "serve",
        "--pure",
        "--hostname",
        "127.0.0.1",
        "--port",
        "0",
    ]
    server = subprocess.Popen(
        command,
        env=env,
        cwd=project,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    try:
        outputs = []
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(x) for x in server.stdout], daemon=True).start()
        for _ in range(10):
            line = lines.get(timeout=8)
            outputs.append(line)
            endpoint = re.search(r"http://127\.0\.0\.1:(\d+)", line)
            if endpoint:
                break
        if not endpoint:
            raise RuntimeError(outputs)
        base = endpoint.group(0)
        auth = "Basic " + base64.b64encode(b"opencode:synthetic-server-token").decode()
        header = {"Authorization": auth, "x-opencode-directory": str(project)}

        def get(path, payload=None, authorization=True):
            headers = header if authorization else {}
            data = json.dumps(payload).encode() if payload is not None else None
            req = urllib.request.Request(
                base + path,
                data=data,
                headers={**headers, **({"Content-Type": "application/json"} if data else {})},
            )
            with urllib.request.urlopen(req, timeout=20) as response:
                return json.load(response)

        try:
            get("/session", authorization=False)
            raise AssertionError("missing authentication")
        except urllib.error.HTTPError as error:
            assert error.code == 401
        session = get("/session", {"title": "synthetic workplan evidence"})
        sid = session["id"]
        assert session.get("directory") == str(project), session
        fetched = get("/session/" + sid)
        assert fetched["id"] == sid and fetched["directory"] == str(project)
        scopefile.write_text(
            json.dumps(
                {
                    "session": sid,
                    "directory": str(project),
                    "socket": str(witness),
                    "key": os.urandom(32).hex(),
                    "provider": PROVIDER,
                    "model": MODEL,
                }
            )
        )
        scopefile.chmod(0o600)
        ready = threading.Event()
        events = queue.Queue()
        lines_seen = []

        def stream():
            req = urllib.request.Request(
                base + "/event", headers={**header, "Accept": "text/event-stream"}
            )
            with urllib.request.urlopen(req, timeout=20) as response:
                for line in response:
                    if line.startswith(b"data:"):
                        frame = json.loads(line[5:])
                        events.put(frame)
                        if frame["type"] == "server.connected":
                            ready.set()
                        if (
                            frame["type"] == "session.idle"
                            and frame.get("properties", {}).get("sessionID") == sid
                        ):
                            return

        reader = threading.Thread(target=stream, daemon=True)
        reader.start()
        assert ready.wait(8)
        tmux = [
            str(options.tmux.resolve(strict=True)),
            "-S",
            str(root / "owned-tmux.sock"),
            "-f",
            "/dev/null",
        ]
        attached = [
            "/usr/bin/sandbox-exec",
            "-p",
            profile,
            str(options.opencode.resolve(strict=True)),
            "attach",
            base,
            "--dir",
            str(project),
            "--session",
            sid,
        ]
        subprocess.check_call(
            [
                *tmux,
                "new-session",
                "-d",
                "-x",
                "120",
                "-y",
                "40",
                "-c",
                str(project),
                "exec " + shlex.join(attached),
            ],
            env={**env, "TERM": "xterm-256color"},
        )
        from types import SimpleNamespace

        from kirabridge.cli_adapters.opencode import OpenCodeAdapter

        renderer = OpenCodeAdapter()
        binding = SimpleNamespace(busy_pattern="esc interrupt|esc to interrupt")

        def screen():
            return subprocess.check_output([*tmux, "capture-pane", "-p"], text=True, timeout=3)

        for _ in range(75):
            before = screen()
            if renderer.observe(before, binding)["ready"]:
                break
            time.sleep(0.075)
        print("initial_composer", renderer.observe(before, binding))
        assert renderer.observe(before, binding)["ready"], before
        import asyncio

        if options.threaddesk_server:
            tui_pid = int(subprocess.check_output([*tmux, "display-message", "-p", "#{pane_pid}"]))
            assert session["version"] == "1.4.4"

            def send_initial():
                subprocess.check_call([*tmux, "send-keys", "-l", "Begin fixture workplan"])
                subprocess.check_call([*tmux, "send-keys", "Enter"])

            emit(
                asyncio.run(
                    exercise_bridge(
                        root, project, base, server.pid, tui_pid, sid, scopefile, get, send_initial
                    )
                )
            )
            sys.exit(0)

        from kirabridge.workplan_opencode import observe_turn

        asyncio.run(
            require_listener(
                SimpleNamespace(server_url=base), SimpleNamespace(backend_pid=server.pid)
            )
        )
        os.environ["KB_OPENCODE_PROBE_USER"] = "opencode"
        os.environ["KB_OPENCODE_PROBE_PASSWORD"] = "synthetic-server-token"
        observation = queue.Queue()
        started = threading.Event()

        def receive_observer():
            import kirabridge.workplan_opencode as op

            original = op.OpenCodeEventCursor.accept

            def accept(self, event):
                value = original(self, event)
                if event["type"] == "server.connected":
                    started.set()
                return value

            op.OpenCodeEventCursor.accept = accept
            cfg = SimpleNamespace(
                server_url=base,
                model=f"{PROVIDER}/{MODEL}",
                server_username_env="KB_OPENCODE_PROBE_USER",
                server_password_env="KB_OPENCODE_PROBE_PASSWORD",
            )
            try:
                observation.put(
                    asyncio.run(
                        observe_turn(
                            cfg, sid, str(project), lambda: server.poll() is None, timeout=12
                        )
                    )
                )
            except Exception as exc:
                observation.put(exc)

        observer = threading.Thread(target=receive_observer, daemon=True)
        observer.start()
        assert started.wait(8)
        subprocess.check_call([*tmux, "send-keys", "-l", "Native attached synthetic turn."])
        subprocess.check_call([*tmux, "send-keys", "Enter"])
        reader.join(7)
        assert not reader.is_alive()
        while not events.empty():
            lines_seen.append(events.get())
        messages = get("/session/" + sid + "/message?limit=3")
        status = get("/session/status")
        print("provider_calls", Stub.calls)
        result = next(row for row in reversed(messages) if row["info"]["role"] == "assistant")
        native_observation = observation.get(timeout=15)
        print("read_only_workplan_observer", native_observation)
        assert (
            not isinstance(native_observation, Exception)
            and native_observation.final_text == TEXT
            and native_observation.assistant_id == result["info"]["id"]
        )
        for _ in range(75):
            after = screen()
            if "Auftrag nicht abgearbeitet" in after and renderer.observe(after, binding)["ready"]:
                break
            time.sleep(0.075)
        print(
            "same_attached_tui_composer",
            renderer.observe(after, binding),
            "final_visible",
            "Auftrag nicht abgearbeitet" in after,
        )
        assert (
            "Auftrag nicht abgearbeitet" in after and renderer.observe(after, binding)["ready"]
        ), after
        from kirabridge.workplan_opencode import submit_native

        for _ in range(90):
            if witness.is_socket():
                break
            time.sleep(0.075)
        assert witness.is_socket(), after
        pid = int(
            subprocess.check_output([*tmux, "display-message", "-p", "#{pane_pid}"], text=True)
        )
        attempts = []

        def send(turn):
            return asyncio.run(
                submit_native(
                    scopefile,
                    turn,
                    pid,
                    lambda: True,
                    lambda: attempts.append(turn.user_id) or True,
                )
            )

        from dataclasses import replace

        stale = send(replace(native_observation, assistant_id="msg_Foreign"))
        assert stale == "refused"
        subprocess.check_call([*tmux, "send-keys", "-l", "!"])
        assert send(native_observation) == "refused"
        subprocess.check_call([*tmux, "send-keys", "Escape"])
        subprocess.check_call([*tmux, "send-keys", "-l", "Native draft."])
        assert send(native_observation) == "refused"
        subprocess.check_call([*tmux, "send-keys", "C-u"])
        ready.clear()
        second_reader = threading.Thread(target=stream, daemon=True)
        second_reader.start()
        assert ready.wait(8)
        state = send(native_observation)
        assert state == "attempted", state
        assert send(native_observation) == "refused"
        second_reader.join(8)
        assert not second_reader.is_alive()
        later = get("/session/" + sid + "/message?limit=8")
        follow = [
            row
            for row in later
            if row["info"]["role"] == "user" and row["parts"][0]["text"] == "Weitermachen"
        ]
        assert len(follow) == 1 and follow[0]["info"]["id"] != result["info"]["parentID"]
        assert len(Stub.calls) == 2
        print(
            "native_product_plugin_verified",
            True,
            "shell_draft_stale_replay_refused",
            True,
            "fake_model_requests",
            len(Stub.calls),
        )
        marks = [
            event["properties"]["status"]["type"]
            for event in lines_seen
            if event["type"] == "session.status" and event["properties"]["sessionID"] == sid
        ]
        assert all(mark == "busy" for mark in marks[:-1]) and marks[-1] == "idle"
        assert result["info"]["parentID"] == next(
            m["info"]["id"] for m in messages if m["info"]["role"] == "user"
        )
        receipt = {
            "native_version": session["version"],
            "authenticated_loopback": True,
            "owned_listener_pid_verified": True,
            "exact_session_and_directory": True,
            "status_sequence": marks,
            "native_assistant_and_parent_verified": True,
            "attached_composer_seen_ready": True,
            "native_submit_count": len(follow),
            "fake_model_request_count": len(Stub.calls),
            "negative_cases": ["shell", "draft", "stale cursor", "replay"],
            "kirabridge_source": str(pathlib.Path(workplan_opencode.__file__).resolve()),
        }
        emit(receipt)
    finally:
        if "tmux" in locals():
            subprocess.run(
                [*tmux, "kill-server"],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        server.terminate()
        try:
            server.wait(timeout=3)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=3)
        stub.shutdown()
        stub.server_close()
