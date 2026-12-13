"""The launchd completion sender must start from the release venv with the current config."""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_mcp import http_bridge as live_http_fixture

from kirabridge.event_push import EventError
from kirabridge.session_identity import ENVIRONMENT, end, issue, write_file

SERVE = Path(__file__).parents[1] / "integrations/chat-events/serve.py"


http_bridge = live_http_fixture


@pytest.fixture
def adapter():
    spec = importlib.util.spec_from_file_location("chat_events_test", SERVE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pilot_fixture(config, tmp_path):
    root = tmp_path.resolve() / "connector"
    root.mkdir(mode=0o700)
    state = root / "pilot-events"
    state.mkdir(mode=0o700)
    config.data_dir = str(Path(config.data_dir).resolve())
    return SimpleNamespace(
        principal="chatgpt",
        external_sender=True,
        sender_only=False,
        http_unix_socket=root / "mcp.sock",
        state=state,
        pilot_session_file=Path(config.data_dir) / "sessions" / "chatgpt-1.json",
        allow_callback_host=[],
    )


async def test_private_pilot_authenticates_the_fixed_session(
    adapter, http_bridge, tmp_path, monkeypatch
):
    bridge, _ = http_bridge
    config = bridge.config
    config.principals["chatgpt"] = config.principals.pop("local")
    args = pilot_fixture(config, tmp_path)
    session, key = issue(bridge.store, "chatgpt", "chatgpt")
    write_file(args.pilot_session_file, session, key)
    monkeypatch.setenv(ENVIRONMENT, str(args.pilot_session_file))

    # Neither a normal frontend nor the standalone sender honors the ambient file.
    ordinary = adapter.Backend(config, "chatgpt")
    try:
        assert adapter.HEADER not in ordinary.client.headers
        assert (await ordinary.call("session_whoami", {}))["structuredContent"] == {
            "principal": "chatgpt",
            "session": None,
        }
    finally:
        await ordinary.client.aclose()

    backend = await adapter.pilot_backend(args, config)
    try:
        assert backend.client.headers[adapter.HEADER] == f"{session}:{key}"
        assert backend.client.follow_redirects is False
        assert (await backend.call("session_whoami", {}))["structuredContent"] == {
            "principal": "chatgpt",
            "session": session,
        }
        assert end(bridge.store, session)
        rejected = (await backend.call("session_whoami", {}))["structuredContent"]
        assert rejected["error"]["code"] == "session_unauthorized"
    finally:
        await backend.client.aclose()
    with pytest.raises(RuntimeError, match="^pilot_session_not_verified$") as exc:
        await adapter.pilot_backend(args, config)
    assert key not in str(exc.value)
    assert not args.http_unix_socket.exists()


@pytest.mark.parametrize("file_problem", ["missing", "insecure", "symlink", "injection"])
async def test_pilot_rejects_bad_file_without_network(adapter, config, tmp_path, file_problem):
    args = pilot_fixture(config, tmp_path)
    path = args.pilot_session_file
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if file_problem == "symlink":
        real = path.with_suffix(".other")
        write_file(real, "chatgpt#1", "x" * 43)
        path.symlink_to(real)
    elif file_problem != "missing":
        write_file(path, "chatgpt#1", "X\r\nBAD" if file_problem == "injection" else "x" * 43)
        if file_problem == "insecure":
            path.chmod(0o644)
    with pytest.raises(RuntimeError, match="^pilot_session_file_invalid$"):
        await adapter.pilot_backend(args, config)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("sender_only", True),
        ("external_sender", False),
        ("principal", "local"),
        ("http_unix_socket", None),
        ("allow_callback_host", ["example.invalid"]),
        ("state", Path("/unrelated-event-state")),
    ],
)
async def test_pilot_rejects_other_routes_before_loading_credentials(
    adapter, config, tmp_path, field, value
):
    args = pilot_fixture(config, tmp_path)
    setattr(args, field, value)
    with pytest.raises(RuntimeError, match="^pilot_requires_private_http_and_separate_state$"):
        await adapter.pilot_backend(args, config)


async def test_pilot_rejects_sender_state_and_nonliteral_loopback(adapter, config, tmp_path):
    args = pilot_fixture(config, tmp_path)
    sender_lock = args.state / "sender.lock"
    sender_lock.touch()
    with pytest.raises(RuntimeError, match="^pilot_state_not_private_or_separate$"):
        await adapter.pilot_backend(args, config)
    sender_lock.unlink()
    path = args.pilot_session_file
    write_file(path, "chatgpt#1", "x" * 43)
    config.host = "localhost"
    with pytest.raises(RuntimeError, match="^pilot_literal_loopback_required$"):
        await adapter.pilot_backend(args, config)


@pytest.mark.parametrize("persistent", [False, True])
async def test_sender_recovers_after_exhausted_transient_startup_probes(
    tmp_path, monkeypatch, persistent
):
    spec = importlib.util.spec_from_file_location("chat_events_test", SERVE)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    original_asyncio = adapter.asyncio
    calls, delays = [], []

    async def wait_backend_ready(call):
        calls.append(call)
        if len(calls) == 1:
            raise EventError("backend_startup_unavailable")

    async def sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(adapter, "wait_backend_ready", wait_backend_ready)
    monkeypatch.setattr(
        adapter,
        "asyncio",
        SimpleNamespace(
            sleep=sleep, create_task=original_asyncio.create_task, gather=original_asyncio.gather
        ),
    )
    config = tmp_path / "config.toml"
    config.write_text(
        f'data_dir = "{tmp_path / "data"}"\n'
        '[principals.chatgpt]\ntoken_env = "KB_EVENTS_TEST_TOKEN"\n'
        'capabilities = ["bridge.health", "task.read"]\n'
    )
    monkeypatch.setenv("KB_EVENTS_TEST_TOKEN", "t" * 48)
    state = tmp_path / "event-state"
    *_, lifecycle = adapter.make_sender(
        adapter.load_config(str(config)), "chatgpt", state, [], persistent=persistent
    )
    if not persistent:
        with pytest.raises(EventError, match="backend_startup_unavailable"):
            async with lifecycle(None):
                pytest.fail("embedded sender unexpectedly started")
        assert len(calls) == 1
        assert delays == []
        return

    async with lifecycle(None) as worker:
        assert not worker.done()
    assert len(calls) == 2
    assert delays == [15]
    with sqlite3.connect(state / "events.sqlite3") as db:
        observations = db.execute("SELECT kind FROM observations ORDER BY seq").fetchall()
    assert observations == [("worker_waiting",), ("worker_ready",)]


def test_sender_only_starts_with_current_config_structure(tmp_path):
    calls = []

    class Backend(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((request["params"].get("name"), self.headers["Authorization"]))
            body = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request["id"],
                    "result": {"structuredContent": {"dispatcher_active": True}},
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Backend)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    state = tmp_path / "event-state"
    state.mkdir(mode=0o700)
    config = tmp_path / "config.toml"
    # Sections that crashed the old development-checkout sender (extra_forbidden).
    config.write_text(
        f'data_dir = "{tmp_path / "data"}"\nport = {server.server_port}\n'
        '[principals.chatgpt]\ntoken_env = "KB_EVENTS_TEST_TOKEN"\n'
        'capabilities = ["bridge.health", "task.read"]\n'
        "[threaddesk]\ndynamic_read_proxy = true\ndynamic_tool_proxy = true\n"
        f'[file_transfer]\nenabled = true\nexport_roots = ["{tmp_path}"]\n'
    )
    token = "t" * 48
    process = subprocess.Popen(
        [sys.executable, SERVE, "--config", config, "--state", state, "--sender-only"],
        env={**os.environ, "KB_EVENTS_TEST_TOKEN": token},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 20
        while ("bridge_health", "Bearer " + token) not in calls:
            assert process.poll() is None, process.stderr.read()
            assert time.monotonic() < deadline, "sender never asked backend readiness"
            time.sleep(0.05)
        time.sleep(0.5)
        assert process.poll() is None, process.stderr.read()
    finally:
        process.terminate()
        process.wait(timeout=10)
        server.shutdown()
    assert "Traceback" not in process.stderr.read()
