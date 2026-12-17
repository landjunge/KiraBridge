"""Exact Codex 0.178.0 managed host pin and same-root protocol fixtures."""

from contextlib import asynccontextmanager

import pytest
from test_native_codex_delivery import Protocol
from test_native_codex_host_identity import _binding, _release
from test_native_codex_turn import ROOT, FakeApp

from kirabridge.bridge_core.config import NativeCodexBinding
from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters import codex_host
from kirabridge.platform_adapters.codex_host import _same_host_line
from kirabridge.platform_adapters.codex_turn import NativeCodexTurns


@pytest.fixture
def assigned(tmp_path):
    home = tmp_path.resolve() / ".codex"
    return _binding(home, _release(home, "0.178.0"), "0.178.0")


def test_01780_config_and_host_pin_are_exact(assigned, tmp_path):
    home = tmp_path.resolve() / ".codex"
    assert assigned.protocol_version == "0.178.0"
    assert _same_host_line(assigned, assigned.host_executable)
    assert not _same_host_line(assigned, _release(home, "0.178.1"))
    assert not _same_host_line(
        assigned, _release(home, "0.178.0", "aarch64-apple-darwin")
    )


@pytest.mark.parametrize("version", ["0.178.1", "0.179.0"])
def test_01780_does_not_allow_neighboring_protocol_pins(assigned, version):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        NativeCodexBinding.model_validate(
            assigned.model_dump() | {"protocol_version": version}
        )


async def test_01780_initializes_and_reads_only_the_assigned_root(assigned):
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


async def test_01780_rejects_nonmatching_handshake_before_read(assigned):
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


async def test_01780_does_not_expand_persisted_thread_resume(assigned):
    protocol = Protocol(assigned)
    protocol.thread.update(status={"type": "notLoaded"}, ephemeral=False)
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_target_not_ready"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
    ]


async def test_01780_turn_delivery_returns_the_exact_root_reply(tmp_path, monkeypatch):
    binding = NativeCodexBinding(
        thread_id=ROOT,
        session_id=ROOT,
        source="cli",
        codex_home=str(tmp_path.resolve()),
        host_executable=str(tmp_path / "codex"),
        protocol_version="0.178.0",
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
