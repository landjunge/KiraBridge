"""Codex 0.177.4 managed host and persisted root. All transports are fixtures."""

import pytest
from test_native_codex_delivery import OTHER, ROOT, Protocol
from test_native_codex_host_identity import _binding, _release

from kirabridge.bridge_core.models import BridgeError
from kirabridge.platform_adapters.codex_host import _same_host_line


@pytest.fixture
def assigned(tmp_path):
    home = tmp_path.resolve() / ".codex"
    return _binding(home, _release(home, "0.177.4"), "0.177.4")


def test_exact_binary_and_architecture(assigned, tmp_path):
    home = tmp_path.resolve() / ".codex"
    assert _same_host_line(assigned, assigned.host_executable)
    assert not _same_host_line(assigned, _release(home, "0.177.3"))
    assert not _same_host_line(assigned, _release(home, "0.177.4", "aarch64-apple-darwin"))


async def test_exact_handshake_required_even_with_same_minor_version(assigned):
    protocol = Protocol(assigned.model_copy(update={"protocol_version": "0.177.5"}))
    with pytest.raises(BridgeError) as error:
        await protocol.host().prepare(assigned)
    assert error.value.code == "native_codex_host_unverified"
    assert [request["method"] for request in protocol.calls] == ["initialize"]


class PersistedRoot(Protocol):
    def __init__(self, binding):
        super().__init__(binding)
        self.thread.update(status={"type": "notLoaded"}, ephemeral=False, canAcceptDirectInput=None)

    def response(self, request):
        if request["method"] == "thread/resume":
            self.calls.append(request)
            assert request["params"] == {"threadId": ROOT, "excludeTurns": True}
            self.thread.update(status={"type": "idle"}, canAcceptDirectInput=True)
            return {"thread": self.thread}
        return super().response(request)


async def test_preflight_restores_only_assigned_persisted_root_and_rereads(assigned):
    protocol = PersistedRoot(assigned)
    prepared = await protocol.host().prepare(assigned)
    assert prepared["operation"] == "turn/start"
    assert [request["method"] for request in protocol.calls] == [
        "initialize",
        "initialized",
        "thread/read",
        "thread/resume",
        "thread/read",
        "thread/turns/list",
    ]


@pytest.mark.parametrize("patch", [{"id": OTHER}, {"ephemeral": True}, {"sessionId": OTHER}])
async def test_unknown_root_cannot_be_restored(assigned, patch):
    protocol = PersistedRoot(assigned)
    protocol.thread.update(patch)
    with pytest.raises(BridgeError):
        await protocol.host().prepare(assigned)
    assert [request["method"] for request in protocol.calls][-1] == "thread/read"
    assert all(request["method"] != "thread/resume" for request in protocol.calls)


@pytest.mark.parametrize("patch", [{"id": OTHER}, {"canAcceptDirectInput": False}])
async def test_fresh_identity_and_input_readiness_required_after_restore(assigned, patch):
    protocol = PersistedRoot(assigned)

    def after_restore(p):
        if p.reads == 2:
            p.thread.update(patch)

    protocol.read_hook = after_restore
    with pytest.raises(BridgeError):
        await protocol.host().prepare(assigned)
    assert protocol.reads == 2
    assert not protocol.inputs()


async def test_cold_resume_waits_for_one_response_without_retry(assigned, monkeypatch):
    import asyncio

    deadlines = []
    timeout = asyncio.timeout

    def track_timeout(delay):
        deadlines.append(delay)
        return timeout(delay)

    monkeypatch.setattr(asyncio, "timeout", track_timeout)
    protocol = PersistedRoot(assigned)
    await protocol.host().prepare(assigned)
    assert deadlines == [3, 3, 15, 3, 3]
    assert sum(request["method"] == "thread/resume" for request in protocol.calls) == 1
