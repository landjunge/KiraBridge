"""Exact Codex 0.178.0 and 0.179.0 managed host and persisted root fixtures."""

from contextlib import asynccontextmanager

import pytest
from test_native_codex_delivery import OTHER, Protocol
from test_native_codex_host_identity import _binding, _release
from test_native_codex_turn import ROOT, FakeApp

from kirabridge.bridge_core.config import NativeCodexBinding
from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import codex_host
from kirabridge.platform_adapters.codex_host import _same_host_line
from kirabridge.platform_adapters.codex_turn import NativeCodexTurns


@pytest.fixture(params=["0.178.0", "0.179.0"])
def assigned(tmp_path, request):
    home = tmp_path.resolve() / ".codex"
    return _binding(home, _release(home, request.param), request.param)


class PersistedRoot(Protocol):
    def __init__(self, binding):
        super().__init__(binding)
        self.thread.update(status={"type": "notLoaded"}, ephemeral=False, canAcceptDirectInput=None)
        self.restored_thread_patch = None

    def response(self, request):
        if request["method"] == "thread/resume":
            self.calls.append(request)
            assert request["params"] == {"threadId": self.binding.thread_id, "excludeTurns": True}
            self.thread.update(status={"type": "idle"}, canAcceptDirectInput=True)
            restored = dict(self.thread)
            if self.restored_thread_patch:
                restored.update(self.restored_thread_patch)
            return {"thread": restored}
        return super().response(request)


def test_config_and_host_pin_are_exact(assigned, tmp_path):
    home = tmp_path.resolve() / ".codex"
    version = assigned.protocol_version
    assert version in {"0.178.0", "0.179.0"}
    assert _same_host_line(assigned, assigned.host_executable)
    assert not _same_host_line(assigned, _release(home, version.removesuffix("0") + "1"))
    assert not _same_host_line(assigned, _release(home, version, "aarch64-apple-darwin"))


@pytest.mark.parametrize("version", ["0.178.1", "0.179.1", "0.180.0"])
def test_does_not_allow_neighboring_protocol_pins(assigned, version):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NativeCodexBinding.model_validate(assigned.model_dump() | {"protocol_version": version})


async def test_initializes_and_reads_only_the_assigned_root(assigned):
    protocol = Protocol(assigned)
    prepared = await protocol.host().prepare(assigned)
    assert prepared["thread_id"] == assigned.thread_id
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/turns/list",
    ]
    read = next(request for request in protocol.calls if request["method"] == "thread/read")
    assert read["params"] == {"threadId": assigned.thread_id, "includeTurns": False}


async def test_rejects_nonmatching_handshake_before_read(assigned):
    protocol = Protocol(assigned)
    response = protocol.response

    def wrong_version(request):
        result = response(request)
        if request["method"] == "initialize":
            result["userAgent"] = "codex-tui/0.178.1 fixture"
        return result

    protocol.response = wrong_version
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_host_unverified"
    assert [request["method"] for request in protocol.calls] == ["initialize"]


async def test_resumes_only_exact_persisted_root_then_fresh_reads(assigned):
    protocol = PersistedRoot(assigned)
    prepared = await protocol.host().prepare(assigned)
    assert prepared["thread_id"] == assigned.thread_id
    assert prepared["operation"] == "turn/start"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
        "thread/read",
        "thread/turns/list",
    ]
    reads = [request for request in protocol.calls if request["method"] == "thread/read"]
    assert all(
        request["params"] == {"threadId": assigned.thread_id, "includeTurns": False}
        for request in reads
    )


@pytest.mark.parametrize("patch", [{"id": OTHER}, {"sessionId": OTHER}, {"source": "cli"}])
async def test_wrong_initial_identity_never_resumes(assigned, patch):
    protocol = PersistedRoot(assigned)
    protocol.thread.update(patch)
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_binding_changed"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
    ]


@pytest.mark.parametrize("ephemeral", [True, None])
async def test_ephemeral_or_unproven_root_never_resumes(assigned, ephemeral):
    protocol = PersistedRoot(assigned)
    if ephemeral is None:
        protocol.thread.pop("ephemeral")
    else:
        protocol.thread["ephemeral"] = ephemeral
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
    ]


@pytest.mark.parametrize(
    "patch",
    [
        {"id": OTHER},
        {"sessionId": OTHER},
        {"source": "cli"},
        {"cwd": "/other/root"},
        {"parentThreadId": OTHER},
        {"attachedToThreadId": OTHER},
    ],
)
async def test_wrong_resume_identity_is_refused_before_fresh_read(assigned, patch):
    protocol = PersistedRoot(assigned)
    protocol.restored_thread_patch = patch
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_binding_changed"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
    ]


async def test_resume_response_must_remain_persisted(assigned):
    protocol = PersistedRoot(assigned)
    protocol.restored_thread_patch = {"ephemeral": True}
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
    ]


@pytest.mark.parametrize("readiness", [None, False, "missing"])
async def test_fresh_read_must_prove_direct_input_readiness(assigned, readiness):
    protocol = PersistedRoot(assigned)

    def after_resume(p):
        if p.reads == 2:
            if readiness == "missing":
                p.thread.pop("canAcceptDirectInput", None)
            else:
                p.thread["canAcceptDirectInput"] = readiness

    protocol.read_hook = after_resume
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
        "thread/read",
    ]


async def test_fresh_read_must_remain_persisted(assigned):
    protocol = PersistedRoot(assigned)

    def ephemeral_after_resume(p):
        if p.reads == 2:
            p.thread["ephemeral"] = True

    protocol.read_hook = ephemeral_after_resume
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
        "thread/read",
    ]


async def test_input_preflight_never_resumes_not_loaded_root(assigned):
    protocol = PersistedRoot(assigned)
    host = protocol.host()
    with pytest.raises(BridgeError) as error:
        async with host.connection(assigned) as (rpc, generation):
            await host.observe(rpc, generation, assigned, resume=False)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
    ]


async def test_final_delivery_does_not_resume_or_start_another_thread(assigned):
    protocol = PersistedRoot(assigned)
    host = protocol.host()
    prepared = await host.prepare(assigned)
    before_delivery = len(protocol.calls)

    async def before_send(_observation):
        return None

    result = await host.deliver(assigned, prepared, "acceptance-fixture", "fixture", before_send)
    delivery_methods = [request["method"] for request in protocol.calls[before_delivery:]]
    assert result["turn_id"] == "new-root-turn"
    assert delivery_methods.count("thread/resume") == 0
    assert delivery_methods.count("thread/start") == 0
    assert delivery_methods[-1] == "turn/start"
    assert [request["method"] for request in protocol.calls].count("thread/resume") == 1


async def test_delivery_reloads_only_exact_root_if_unloaded_after_prepare(assigned):
    protocol = PersistedRoot(assigned)
    host = protocol.host()
    prepared = await host.prepare(assigned)
    protocol.thread.update(status={"type": "notLoaded"}, canAcceptDirectInput=None)
    before_delivery = len(protocol.calls)

    async def before_send(_observation):
        assert protocol.thread["id"] == assigned.thread_id
        assert protocol.thread["sessionId"] == assigned.session_id
        assert protocol.thread["status"] == {"type": "idle"}
        assert protocol.thread["canAcceptDirectInput"] is True

    sent = await host.deliver(assigned, prepared, "acceptance-fixture", "fixture", before_send)
    delivery_methods = [request["method"] for request in protocol.calls[before_delivery:]]
    assert delivery_methods == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
        "thread/read",
        "thread/turns/list",
        "turn/start",
    ]
    assert sent["thread_id"] == assigned.thread_id
    assert sent["turn_id"] == "new-root-turn"
    assert delivery_methods.count("thread/start") == 0
    assert delivery_methods.count("turn/start") == 1
    assert [request["method"] for request in protocol.calls].count("thread/resume") == 2


async def test_delivery_never_resumes_a_different_root_on_the_new_connection(assigned):
    protocol = PersistedRoot(assigned)
    host = protocol.host()
    prepared = await host.prepare(assigned)
    protocol.thread.update(id=OTHER, status={"type": "notLoaded"}, canAcceptDirectInput=None)
    before_delivery = len(protocol.calls)

    async def before_send(_observation):
        pytest.fail("A different root must not reach submission")

    with pytest.raises(BridgeError) as error:
        await host.deliver(assigned, prepared, "acceptance-fixture", "fixture", before_send)
    assert error.value.code == "native_codex_binding_changed"
    assert [request["method"] for request in protocol.calls[before_delivery:]] == [
        "initialize",
        "initialized",
        "thread/read",
    ]


async def test_wait_reply_reads_persisted_completion_after_unload(assigned):
    protocol = PersistedRoot(assigned)
    host = protocol.host()
    prepared = await host.prepare(assigned)

    async def before_send(_observation):
        return None

    sent = await host.deliver(assigned, prepared, "acceptance-fixture", "fixture body", before_send)
    protocol.thread.update(status={"type": "notLoaded"}, canAcceptDirectInput=None)
    protocol.reply_turns = [
        {
            "id": sent["turn_id"],
            "status": "completed",
            "items": [
                {
                    "type": "userMessage",
                    "content": [{"type": "text", "text": "fixture body", "text_elements": []}],
                },
                {"type": "agentMessage", "phase": "final_answer", "text": "PONG"},
            ],
        }
    ]
    before_wait = len(protocol.calls)
    text = await host.wait_reply(
        assigned,
        sent["turn_id"],
        "fixture body",
        timeout=1,
        cwd=sent["thread_cwd"],
        host_generation=sent["host_generation"],
    )
    wait_methods = [request["method"] for request in protocol.calls[before_wait:]]
    assert text == "PONG"
    assert wait_methods == ["initialize", "initialized", "thread/read", "thread/turns/list"]
    assert all(
        method not in {"thread/resume", "thread/start", "turn/start", "turn/steer"}
        for method in wait_methods
    )


@pytest.mark.parametrize("version", ["0.178.0", "0.179.0"])
async def test_turn_delivery_returns_the_exact_root_reply(tmp_path, monkeypatch, version):
    binding = NativeCodexBinding(
        thread_id=ROOT,
        session_id=ROOT,
        source="cli",
        codex_home=str(tmp_path.resolve()),
        host_executable=str(tmp_path / "codex"),
        protocol_version=version,
    )
    app = FakeApp(tmp_path.resolve())

    @asynccontextmanager
    async def connection(_self, _binding):
        yield app, "fixture-generation"

    monkeypatch.setattr(codex_host.CodexHost, "connection", connection)

    async def running(_evidence):
        return None

    result = await NativeCodexTurns().execute(
        binding, "fixture-message", "fixture body", 1, running
    )
    assert result["final_message"] == "ANSWER"
    assert result["reply_source"] == "native_codex_app_server"
    assert result["thread_id"] == ROOT
    assert result["terminal_input_attempted"] is False
    assert result["automatic_retry"] is False
    assert app.sent == ["turn/start"]
    assert app.sent_params[0]["threadId"] == ROOT
    assert app.sent_params[0]["input"][0]["text"] == "fixture body"
