"""Only synthetic local accounts. No OS store, clipboard, network or live ledger."""

import json
import sys
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError
from test_openrouter_adapter import _args, _config, _mock_client, _record, _scoped_catalogue
from test_openrouter_vault import REF, lane, profile

from kirabridge import kiros_accounts
from kirabridge.agent_manager import openrouter_vault
from kirabridge.agent_manager.openrouter import OpenRouterAdapter
from kirabridge.agent_manager.openrouter_credentials import exact_local_credential
from kirabridge.bridge_core.models import BridgeError
from kirabridge.openrouter_models import OPENROUTER_DEFAULT_MODEL

LOCAL = "kiros:openrouter:work"


@pytest.fixture
def accounts(monkeypatch):
    module = SimpleNamespace(
        AccountError=ValueError,
        resolve_local=lambda ref: "synthetic-request-key" if ref == LOCAL else None,
        local_available=lambda ref: ref == LOCAL,
    )
    monkeypatch.setitem(sys.modules, "kiros.accounts", module)
    return module


def test_binding_and_no_mixed_sources(accounts):
    assert exact_local_credential(LOCAL) == "synthetic-request-key"
    assert exact_local_credential("kiros:openrouter:other") is None
    with pytest.raises(ValidationError):
        lane({"other": LOCAL})
    with pytest.raises(ValidationError):
        profile({"reference": LOCAL}, {"reference": REF})
    with pytest.raises(ValidationError):
        profile({"reference": LOCAL, "fallback_on": ["unavailable"]})
    with pytest.raises(ValidationError):
        _config(openrouter_credential_source=LOCAL, openrouter_auto_free=True)
    with pytest.raises(ValidationError):
        profile({"reference": "kiros:openrouter:sk-secret"})
    engine = profile({"reference": LOCAL})
    cfg = SimpleNamespace(
        agents={"worker": engine}, principals={"kiros": SimpleNamespace(agents=["worker"])}
    )
    grant = lane({"work": LOCAL})
    assert openrouter_vault.bound_models(cfg, grant, "work", LOCAL) == {OPENROUTER_DEFAULT_MODEL}
    assert not openrouter_vault.vault_models(cfg, grant, "work", LOCAL)
    accounts.local_available = lambda ref: False
    assert not openrouter_vault.bound_models(cfg, grant, "work", LOCAL)


def test_native_account_actions_recheck_ledger(monkeypatch, accounts):
    cfg = SimpleNamespace(
        workflow_control=SimpleNamespace(openrouter_workers={"one": lane({"shared": REF})}),
        principals={"kiros": SimpleNamespace(agents=["worker"])},
    )
    calls = []

    def add(provider, name, source, ref):
        calls.append((provider, name, source, ref))
        return {"account": name, "credential_ref": ref or LOCAL}

    accounts.add = add
    monkeypatch.setattr(openrouter_vault, "account_bound", lambda *args: True)
    assert kiros_accounts.vault_choices(cfg) == {"shared": REF}
    assert kiros_accounts.setup(cfg, "4allpass", "shared") == {"status": "ok"}
    monkeypatch.setattr(openrouter_vault, "account_bound", lambda *args: False)
    assert kiros_accounts.setup(cfg, "4allpass", "shared") == {"status": "unavailable"}
    assert kiros_accounts.setup(cfg, "clipboard", "work") == {"status": "ok"}
    assert kiros_accounts.setup(cfg, "clipboard", "sk-invalid") == {"status": "invalid"}
    assert calls == [
        ("openrouter", "shared", "4allpass", REF),
        ("openrouter", "work", "clipboard", None),
    ]


@pytest.mark.asyncio
async def test_local_alias_uses_fixed_free_route_without_worker_or_vault(accounts, monkeypatch):
    requests = []
    events = []

    def handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer synthetic-request-key"
        body = json.loads(request.content)
        assert body["provider"]["allow_fallbacks"] is False
        assert body["provider"]["max_price"] == {"prompt": 0, "completion": 0}
        return httpx.Response(
            200,
            json={
                "id": "test",
                "model": OPENROUTER_DEFAULT_MODEL,
                "choices": [
                    {"message": {"content": "ok", "role": "assistant"}, "finish_reason": "stop"}
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost": 0},
            },
        )

    _mock_client(monkeypatch, handler)
    cfg = _config(openrouter_credential_source=LOCAL, openrouter_fallback_models=[])

    async def execute(principal):
        return await OpenRouterAdapter(model_catalog_reader=_scoped_catalogue()).execute(
            {"principal": principal},
            _args(),
            cfg,
            [],
            lambda v: _record(events, v),
            lambda v: _record(events, v),
        )

    with pytest.raises(BridgeError):
        await execute("remote")
    assert (await execute("kiros"))["success"]
    result = await execute("local")
    assert result["success"] and "synthetic-request-key" not in json.dumps([events, result])
    accounts.resolve_local = lambda ref: None
    monkeypatch.setenv("OPENROUTER_API_KEY", "unused")
    with pytest.raises(BridgeError):
        await execute("local")
    assert len(requests) == 2


def test_local_worker_credentials_never_use_generic_session_authority(accounts):
    from kirabridge.agent_manager.openrouter import bridge_scoped_credentials
    from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus

    cfg = SimpleNamespace(agents={"worker": profile({"reference": LOCAL})})
    authority = bridge_scoped_credentials(cfg, None, None)
    assert (
        authority.status(
            LOCAL, "openrouter", OPENROUTER_DEFAULT_MODEL, CredentialIdentity("worker", "kiros#1")
        )
        is CredentialStatus.DENIED
    )
