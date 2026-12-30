"""The ChatGPT front end must not replay calls after a backend transport failure."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from kirabridge.task_observation import MAX_WAIT_SECONDS


@pytest.mark.parametrize("endpoint", ["task_submit", "task_request"])
@pytest.mark.parametrize("failure", [httpx.ReadTimeout, httpx.RemoteProtocolError])
async def test_backend_allows_submission_observation_and_never_retries(
    monkeypatch, failure, endpoint
):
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
            await backend.call(endpoint, {})
    assert len(attempts) == 1
    timeout = attempts[0].extensions["timeout"]
    # Both task endpoints bound observe_submitted_task by MAX_WAIT_SECONDS.
    # A shielded native attempt can outlive that HTTP response.
    assert MAX_WAIT_SECONDS < timeout["read"] <= 90
    assert timeout["connect"] <= 5 and timeout["pool"] <= 5


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("appcard_batch", {"order": {}}),
        ("action_request", {"finder_reads": [{}]}),
    ],
)
async def test_order_transport_has_no_total_read_deadline(monkeypatch, name, arguments):
    path = Path(__file__).parents[1] / "integrations/chat-events/serve.py"
    spec = importlib.util.spec_from_file_location("chat_transport_test", path)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    config = SimpleNamespace(host="127.0.0.1", port=8765, tls_cert=None)
    monkeypatch.setattr(adapter, "credentials", lambda *_: "fixture")
    backend = adapter.Backend(config, "chatgpt")
    attempts = []

    async def reject(request):
        attempts.append(request)
        return httpx.Response(413)

    async with backend.client, httpx.AsyncClient(transport=httpx.MockTransport(reject)) as client:
        backend.client = client
        result = (await backend.call(name, arguments))["structuredContent"]
    assert len(attempts) == 1
    assert result["submitted"] is False and result["error"]["http_status"] == 413
    assert attempts[0].extensions["timeout"] == {"read": None, "connect": 5, "pool": 5, "write": 25}
