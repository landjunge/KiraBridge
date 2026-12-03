import asyncio
import json
import os
import socket
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import httpx
import pytest

from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.workplan_opencode import (
    OpenCodeEventCursor,
    OpenCodeTurn,
    _wire_tag,
    observe_turn,
    same_user_after_idle,
    submit_native,
)
from kirabridge.workplan_opencode_service import (
    OpenCodeWorkplan,
    OpenCodeWorkplanScope,
    require_listener,
)

SESSION = "ses_Workplan"
MODEL = {"providerID": "fixture-provider", "modelID": "fixture-model"}
ANSWER = "Local synthetic proof.\nAuftrag nicht abgearbeitet"


@pytest.mark.asyncio
async def test_opencode_profile_defaults_to_disabled_and_cannot_start_without_scope(bridge):
    manager = bridge.workplan_loop.opencode
    assert bridge.config.workplan_loop.opencode is None
    assert not manager.enabled
    assert manager.task is None
    with pytest.raises(BridgeError) as error:
        await manager.start()
    assert error.value.code == "workplan_opencode_scope"
    assert manager.task is None


@pytest.mark.skipif(
    sys.platform != "darwin", reason="Native OpenCode listening PID proof is macOS-only"
)
@pytest.mark.asyncio
async def test_native_listener_attestation_verifies_the_owned_pid_and_address():
    with socket.socket() as owned:
        owned.bind(("127.0.0.1", 0))
        owned.listen(1)
        profile = SimpleNamespace(server_url=f"http://127.0.0.1:{owned.getsockname()[1]}")
        await require_listener(profile, SimpleNamespace(backend_pid=os.getpid()))
        with pytest.raises(BridgeError):
            await require_listener(profile, SimpleNamespace(backend_pid=1))


@pytest.fixture
def native(tmp_path):
    directory = str(tmp_path.resolve())
    user = {
        "sessionID": SESSION,
        "role": "user",
        "id": "msg_User",
        "model": MODEL,
        "time": {"created": 1000},
    }
    assistant = {
        "sessionID": SESSION,
        "role": "assistant",
        "id": "msg_Assistant",
        "parentID": user["id"],
        "path": {"cwd": directory},
        **MODEL,
        "time": {"created": 1100, "completed": 1200},
        "finish": "stop",
    }

    def message(info):
        return {"type": "message.updated", "properties": {"sessionID": SESSION, "info": info}}

    def status(value):
        return {
            "type": "session.status",
            "properties": {"sessionID": SESSION, "status": {"type": value}},
        }

    messages = [
        {"info": user, "parts": []},
        {
            "info": assistant,
            "parts": [
                {
                    "sessionID": SESSION,
                    "messageID": "msg_Assistant",
                    "type": "text",
                    "text": ANSWER,
                },
            ],
        },
    ]
    sequence = [
        {"type": "server.connected"},
        message(user),
        status("busy"),
        message({**assistant, "time": {"created": 1100}, "finish": None}),
        status("busy"),
        message(user),
        message(assistant),
        status("idle"),
    ]
    return SimpleNamespace(
        directory=directory,
        user=user,
        assistant=assistant,
        message=message,
        status=status,
        sequence=sequence,
        messages=messages,
    )


@pytest.mark.parametrize("fault", ["new_user", "foreign_parent", "no_final", "retry", "no_busy"])
def test_ambiguous_live_boundaries_do_not_produce_a_turn(native, fault):
    cursor = OpenCodeEventCursor(SESSION, native.directory, MODEL)
    sequence = list(native.sequence)
    if fault == "new_user":
        sequence.insert(-2, native.message({**native.user, "id": "msg_OtherUser"}))
    elif fault == "foreign_parent":
        sequence[-2] = native.message({**native.assistant, "parentID": "msg_Foreign"})
    elif fault == "no_final":
        sequence[-2] = native.message({**native.assistant, "time": {"created": 1100}})
    elif fault == "retry":
        sequence.insert(-1, native.status("retry"))
    else:
        sequence = [item for item in sequence if item != native.status("busy")]
    assert all(cursor.accept(item) is None for item in sequence)


class EventFragments(httpx.AsyncByteStream):
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        for index in range(0, len(self.data), 19):
            yield self.data[index : index + 19]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault", [None, "new_tail", "busy", "scope_change", "reconnect", "foreign_workspace"]
)
async def test_live_reader_only_uses_exact_owner_status_and_readback(native, monkeypatch, fault):
    monkeypatch.setenv("KB_TEST_OPENCode_USER", "fixture")
    monkeypatch.setenv("KB_TEST_OPENCode_PASSWORD", "fixture-password")
    config = SimpleNamespace(
        server_url="http://127.0.0.1:19876",
        model="/".join(MODEL.values()),
        server_username_env="KB_TEST_OPENCode_USER",
        server_password_env="KB_TEST_OPENCode_PASSWORD",
    )
    paths = []
    current = True
    expected_auth = httpx.BasicAuth("fixture", "fixture-password")
    check = httpx.Request("GET", config.server_url)
    next(expected_auth.auth_flow(check))

    def reply(request):
        nonlocal current
        path = request.url.path
        paths.append(path)
        assert request.method == "GET"
        assert request.url.params["directory"] == native.directory
        assert request.headers["authorization"] == check.headers["authorization"]
        if path == f"/session/{SESSION}":
            directory = "/elsewhere" if fault == "foreign_workspace" else native.directory
            return httpx.Response(
                200, json={"id": SESSION, "directory": directory, "version": "1.4.4"}
            )
        if path == "/event":
            sequence = list(native.sequence)
            if fault == "reconnect":
                sequence.insert(-1, sequence[0])
            body = b"".join(b"data: " + json.dumps(item).encode() + b"\n\n" for item in sequence)
            return httpx.Response(
                200, stream=EventFragments(body), headers={"content-type": "text/event-stream"}
            )
        if path == f"/session/{SESSION}/message":
            confirmed = native.messages
            if fault == "new_tail":
                confirmed = [
                    *confirmed,
                    {"info": {**native.user, "id": "msg_Foreign"}, "parts": []},
                ]
            return httpx.Response(200, json=confirmed)
        assert path == "/session/status"
        if fault == "scope_change":
            current = False
        result = {SESSION: {"type": "busy"}} if fault == "busy" else {}
        return httpx.Response(200, json=result)

    if fault in ("scope_change", "reconnect", "foreign_workspace"):
        with pytest.raises(BridgeError):
            await observe_turn(
                config,
                SESSION,
                native.directory,
                lambda: current,
                transport=httpx.MockTransport(reply),
            )
    else:
        turn = await observe_turn(
            config, SESSION, native.directory, lambda: current, transport=httpx.MockTransport(reply)
        )
        assert paths == [
            f"/session/{SESSION}",
            "/event",
            f"/session/{SESSION}/message",
            "/session/status",
        ]
        if fault:
            assert turn is None
        else:
            assert turn.final_text == ANSWER
            assert (turn.user_id, turn.assistant_id, turn.completed_at) == (
                "msg_User",
                "msg_Assistant",
                1200,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "peer_changed", "decided", "unconfirmed"])
async def test_native_submit_authenticates_the_peer_and_consumes_before_writing(monkeypatch, fault):
    with TemporaryDirectory(prefix="kboc-", dir="/tmp") as temporary:
        root = Path(temporary).resolve()
        endpoint = root / "tui.sock"
        scope_path = root / "scope.json"
        key = b"x" * 32
        scope_path.write_text(
            json.dumps({"socket": str(endpoint), "key": key.hex(), "session": SESSION})
        )
        scope_path.chmod(0o600)
        history = []

        async def handler(reader, writer):
            try:
                body = await reader.readline()
                if not body:
                    return
                history.append("write")
                request = json.loads(body)
                identity = [request[field] for field in ("nonce", "session", "user", "assistant")]
                assert request["auth"] == _wire_tag(key, ["submit", *identity])
                tag = (
                    "0" * 64
                    if fault == "unconfirmed"
                    else _wire_tag(
                        key,
                        ["attempted", *identity, os.getpid()],
                    )
                )
                writer.write(json.dumps({"state": "attempted", "auth": tag}).encode() + b"\n")
                await writer.drain()
            finally:
                writer.close()

        def reserve():
            history.append("reserve")
            return fault != "decided"

        monkeypatch.setattr(
            "kirabridge.workplan_opencode._peer_pid",
            lambda _: os.getpid() + int(fault == "peer_changed"),
        )
        server = await asyncio.start_unix_server(handler, path=endpoint)
        endpoint.chmod(0o600)
        turn = OpenCodeTurn(SESSION, "msg_User", "msg_Assistant", 1, 1200, ANSWER)
        async with server:
            if fault:
                with pytest.raises(BridgeError):
                    await submit_native(scope_path, turn, os.getpid(), lambda: True, reserve)
            else:
                assert (
                    await submit_native(scope_path, turn, os.getpid(), lambda: True, reserve)
                    == "attempted"
                )
        expected = {"peer_changed": [], "decided": ["reserve"]}.get(fault, ["reserve", "write"])
        assert history == expected


@pytest.mark.parametrize(
    "change",
    [
        {"id": "msg_New"},
        {"sessionID": "ses_other"},
        {"time": {"created": 2}},
        {"model": {"providerID": "other", "modelID": "other"}},
        {"agent": "different"},
    ],
)
def test_post_idle_update_keeps_entire_prior_user_identity(change):
    original = {
        "id": "msg_Prior",
        "sessionID": SESSION,
        "role": "user",
        "model": MODEL,
        "time": {"created": 1},
    }
    summary = {"title": "post-idle update"}
    assert same_user_after_idle({**original, "summary": summary}, original)
    assert not same_user_after_idle({**original, "summary": summary, **change}, original)


@pytest.mark.asyncio
@pytest.mark.parametrize("backend", ["json", "sqlite"])
async def test_open_open_completed_stays_on_one_live_connection(native, monkeypatch, backend):
    process_pair = {"backend": 2, "tui": 123}
    scope = OpenCodeWorkplanScope(
        principal="local",
        host_session="opencode#1",
        native_session=SESSION,
        workspace=native.directory,
        profile="opencode",
        backend_pid=2,
        backend_generation="a" * 64,
        tui_generation=digest(process_pair),
        tui_scope=f"{native.directory}/scope.json",
        whiteboard_id="workplan-board",
        threaddesk_workspace=native.directory,
        threaddesk_workspace_id="ws-" + "0" * 32,
    ).with_owner_backend(backend)
    terminal = SimpleNamespace(agent_pid=123)
    profile = SimpleNamespace(
        kind="opencode_http",
        server_url="http://127.0.0.1:19876",
        model="/".join(MODEL.values()),
        server_username_env="KB_TEST_OPENCode_USER",
        server_password_env="KB_TEST_OPENCode_PASSWORD",
    )
    monkeypatch.setenv("KB_TEST_OPENCode_USER", "fixture")
    monkeypatch.setenv("KB_TEST_OPENCode_PASSWORD", "fixture-password")
    monkeypatch.setattr(
        "kirabridge.permissions.decision", lambda *_args, **_kwargs: {"automatic": True}
    )
    frames = asyncio.Queue()
    recorded = {}
    sent = []
    accept_count = 0
    active_contexts = []
    tail = []

    def broadcast(event):
        frames.put_nowait(b"data: " + json.dumps(event).encode() + b"\n\n")

    def next_turn(number, *, completed=False):
        nonlocal tail
        user = {**native.user, "id": f"msg_User{number}", "time": {"created": 1000 * number}}
        answer = {
            **native.assistant,
            "id": f"msg_Assistant{number}",
            "parentID": user["id"],
            "time": {"created": 1000 * number + 10, "completed": 1000 * number + 20},
        }
        body = "Auftrag erledigt" if completed else ANSWER
        tail = [
            {"info": user, "parts": []},
            {
                "info": answer,
                "parts": [
                    {"sessionID": SESSION, "messageID": answer["id"], "type": "text", "text": body},
                ],
            },
        ]
        for event in (
            native.message(user),
            native.status("busy"),
            native.message(answer),
            native.status("idle"),
            native.message({**user, "summary": {"title": "post-idle update"}}),
        ):
            broadcast(event)

    class LiveStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            broadcast({"type": "server.connected"})
            while (chunk := await frames.get()) is not None:
                yield chunk

    def reply(request):
        nonlocal accept_count
        if request.url.path == "/event":
            accept_count += 1
            return httpx.Response(
                200, stream=LiveStream(), headers={"content-type": "text/event-stream"}
            )
        if request.url.path.endswith("/message"):
            return httpx.Response(200, json=tail)
        if request.url.path == "/session/status":
            return httpx.Response(200, json={})
        return httpx.Response(
            200,
            json={
                "id": SESSION,
                "directory": native.directory,
                "version": "1.4.4",
            },
        )

    async def read_status(_principal, exact_scope, receipt):
        assert exact_scope == scope
        if receipt["turn_id"] == scope.turn_id("msg_User3"):
            return ("completed", "entry-3", 3, 1)
        return ("open", "entry-open", 1, 1)

    def record(key, state, principal, assigned, turn_id, _entry=None):
        assert principal == scope.principal and assigned == scope
        if key in recorded:
            return False
        recorded[key] = (turn_id, state)
        if state == "completed":
            frames.put_nowait(None)
        return True

    async def listener(_profile, _scope):
        return None

    async def submit(_scope_path, result, pid, fresh, reserve):
        assert pid == terminal.agent_pid and fresh()
        assert reserve()
        sent.append(result.user_id)
        next_turn(len(sent) + 1, completed=len(sent) == 2)
        # A newer native turn can arrive before this transport reply settles.
        await asyncio.sleep(0.02)
        return "attempted"

    monkeypatch.setattr("kirabridge.workplan_opencode_service.require_listener", listener)
    monkeypatch.setattr("kirabridge.workplan_opencode.submit_native", submit)
    monkeypatch.setattr("kirabridge.workplan_opencode_service.sys.platform", "darwin")
    monkeypatch.setattr(
        "kirabridge.workplan_opencode_service.backend_generation",
        lambda _pid: scope.backend_generation,
    )
    monkeypatch.setattr(
        "kirabridge.session_identity.sessions",
        lambda *_: [{"id": scope.host_session, "agent": "opencode", "state": "active"}],
    )
    bridge = SimpleNamespace(
        config=SimpleNamespace(
            threaddesk=SimpleNamespace(
                enabled=True, storage=backend, workspace=scope.threaddesk_workspace
            ),
            workplan_loop=SimpleNamespace(opencode=scope.with_owner_backend(None)),
            visible_handoffs=SimpleNamespace(bindings={"opencode": terminal}),
            agents={"opencode": profile},
        ),
        visible_handoffs=SimpleNamespace(
            fresh_pair=lambda *_: process_pair,
            recorded_generations=lambda *_: process_pair,
        ),
        security=SimpleNamespace(principal=lambda *_: SimpleNamespace(agents=["opencode"])),
        store=SimpleNamespace(assert_accepting=lambda: None),
    )
    manager = OpenCodeWorkplan(bridge, SimpleNamespace(_read_status=read_status, _record=record))
    manager.task = asyncio.get_running_loop().create_future()

    def active(value):
        manager.active_user = value
        if value is not None:
            current = manager.context(scope.principal, scope.host_session)["turn_id"]
            if not active_contexts or active_contexts[-1] != current:
                active_contexts.append(current)

    await observe_turn(
        profile,
        SESSION,
        native.directory,
        lambda: True,
        timeout=4,
        transport=httpx.MockTransport(reply),
        on_connected=lambda: next_turn(1),
        on_active=active,
        on_turn=lambda result, current: manager.finish(scope, profile, terminal, result, current),
    )
    assert accept_count == 1
    assert sent == ["msg_User1", "msg_User2"]
    assert active_contexts == [scope.turn_id(f"msg_User{i}") for i in (1, 2, 3)]
    assert list(recorded.values()) == [
        (active_contexts[0], "attempt_unknown"),
        (active_contexts[1], "attempt_unknown"),
        (active_contexts[2], "completed"),
    ]
