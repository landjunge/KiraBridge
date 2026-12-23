"""The ChatGPT front end must not replay calls after a backend transport failure."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from kirabridge.task_manager.direct import NativeAdmission


@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_backend_allows_native_admission_and_never_retries(monkeypatch, failure):
    path = Path(__file__).parents[1] / "integrations/chat-events/serve.py"
    spec = importlib.util.spec_from_file_location("chat_transport_test", path)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    config = SimpleNamespace(host="127.0.0.1", port=8765, tls_cert=None)
    monkeypatch.setattr(adapter, "credentials", lambda *args: "test")
    attempts = []

    async def fail(request):
        attempts.append(request)
        raise failure("response lost")

    client = httpx.AsyncClient

    def isolated_client(**options):
        assert 0 < options["limits"].keepalive_expiry < 5
        return client(transport=httpx.MockTransport(fail), **options)

    monkeypatch.setattr(adapter.httpx, "AsyncClient", isolated_client)
    backend = adapter.Backend(config, "chatgpt")
    async with backend.client:
        with pytest.raises(failure, match="response lost"):
            await backend.call("task_submit", {})
    assert len(attempts) == 1
    timeout = attempts[0].extensions["timeout"]
    assert NativeAdmission.timeout < timeout["read"] <= 90
    assert timeout["connect"] <= 5 and timeout["pool"] <= 5
