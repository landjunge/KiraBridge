"""Synthetic catalogue, ledger, 4AllPass and HTTP transport only."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from pydantic import ValidationError

from kirabridge.agent_manager import AgentManager, groq
from kirabridge.bridge_core.config import AgentConfig, Config, PrincipalConfig
from kirabridge.bridge_core.models import AgentInput, BridgeError, UncertainExecution
from kirabridge.model_router import GROQ
from kirabridge.model_router.preview import preview

MODEL = "openai/gpt-oss-20b"
FAKE = "synthetic-only-credential"


@pytest.fixture
def case(monkeypatch, tmp_path):
    profile = AgentConfig(
        kind="groq_api",
        model=MODEL,
        groq_allow_paid=True,
        groq_max_cost_usd="0.001",
        groq_max_output_tokens=128,
    )
    manager = AgentManager(Config(agents={"worker": profile}), None)
    principal = PrincipalConfig(agents=["worker"])
    args = AgentInput(agent="worker", prompt="Synthetic task", cwd=str(tmp_path), model=MODEL)
    gate = Mock(
        return_value={
            "decision": "allow",
            "reason": "within_budget",
            "limit_source": "user_envelope",
        }
    )
    ledger = Mock()
    manager.tollgate_loader = lambda: gate
    manager.tollgate_recorder = lambda: ledger
    resolver = Mock(return_value=FAKE)
    package = SimpleNamespace(__file__=str(tmp_path / "__init__.py"))
    credentials = SimpleNamespace(
        __file__=str(tmp_path / "accounting" / "credentials.py"), value=resolver
    )
    monkeypatch.setattr(groq, "load_pinned_tollgate", lambda settings: package)
    monkeypatch.setitem(
        sys.modules, "tollgate.accounting", SimpleNamespace(credentials=credentials)
    )
    prices = [
        {
            "component": name,
            "amount": rate,
            "status": "official",
            "currency": "USD",
            "unit": "1M_tokens",
        }
        for name, rate in [("input", "0.17"), ("output", "0.36"), ("cache_read", "0.09")]
    ]
    row = {
        "provider": "groq",
        "model": MODEL,
        "capabilities": ["text", "tools", "reasoning"],
        "context_tokens": 131072,
        "max_output_tokens": 65536,
        "prices": prices,
    }
    catalog = {
        "source": "tollgate",
        "provider": "groq",
        "status": "available",
        "models": [row],
        "sync": {"synced": True, "stale_warning": False},
        "catalog_revision": {"revision": 9},
    }
    reader = AsyncMock(return_value=catalog)
    manager.tollgate_model_catalog.read_provider = reader
    reply = {
        "model": MODEL,
        "usage": {"prompt_tokens": 12, "completion_tokens": 3},
        "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "done"}}],
    }
    send = Mock(side_effect=lambda req: httpx.Response(200, json=reply))
    manager.adapters["groq_api"].transport = httpx.MockTransport(send)
    running = AsyncMock()

    async def run(**changes):
        return await manager.execute(
            {"id": "test"}, args.model_copy(update=changes), principal, running, AsyncMock()
        )

    return SimpleNamespace(**locals())


async def test_fixed_dispatch_and_booking(case):
    c = case
    result = await c.run()
    c.reader.assert_awaited_once_with("groq", [MODEL])
    c.gate.assert_called_once_with("worker")
    c.resolver.assert_called_once_with("4allpass:groq")
    c.send.assert_called_once()
    request = c.send.call_args.args[0]
    assert request.method == "POST" and str(request.url) == GROQ.endpoint
    assert request.headers["Authorization"] == "Bearer " + FAKE
    assert json.loads(request.content) == {
        "model": MODEL,
        "messages": [{"role": "user", "content": "Synthetic task"}],
        "stream": False,
        "max_completion_tokens": 128,
    }
    assert result["success"] and result["text"] == "done"
    assert result["evidence"]["reported_cost_usd"] is None
    assert result["evidence"]["tollgate_booking"] == "recorded"
    c.ledger.assert_called_once_with(
        "groq",
        op="agent_run",
        usd=0.00000312,
        tokens_in=12,
        tokens_out=3,
        consumer="worker",
        meta={"source": "kirabridge"},
    )
    assert FAKE not in repr((result, c.running.call_args, c.ledger.call_args))


@pytest.mark.parametrize(
    "reason",
    [
        "deny",
        "unknown",
        "disabled",
        "broken",
        "exhausted",
        "different",
        "no_pin",
        "unknown_price",
        "stale",
        "retired",
        "wrong_provider",
        "no_paid",
        "cap",
        "tools",
        "unauthorized",
    ],
)
async def test_rejection_before_access(case, reason):
    c = case
    changes = {}
    if reason in ("deny", "unknown"):
        c.gate.return_value["decision"] = reason
    elif reason == "disabled":
        c.manager.config.workflow_control.budget = False
    elif reason == "broken":
        c.gate.side_effect = RuntimeError(FAKE)
    elif reason == "exhausted":
        c.gate.return_value["plan"] = {"fresh": True, "limit_status": "exhausted"}
    elif reason == "different":
        changes["model"] = "openai/gpt-oss-120b"
    elif reason == "no_pin":
        changes["model"] = None
    elif reason == "unknown_price":
        c.prices[0].update(amount=None, status="unknown")
    elif reason == "stale":
        c.catalog["sync"]["stale_warning"] = True
    elif reason == "retired":
        c.row["lifecycle"] = "retired"
    elif reason == "wrong_provider":
        c.row["provider"] = "grok"
    elif reason == "no_paid":
        c.profile.groq_allow_paid = False
    elif reason == "cap":
        c.profile.groq_max_output_tokens = 32768
    elif reason == "tools":
        changes["mcp_operations"] = ["file.read"]
    elif reason == "unauthorized":
        c.principal.agents = []
    with pytest.raises(BridgeError) as err:
        await c.run(**changes)
    assert FAKE not in str(err.value)
    c.resolver.assert_not_called()
    c.send.assert_not_called()
    c.ledger.assert_not_called()


@pytest.mark.parametrize(
    "failure", ["redirect", "timeout", "wrong_model", "echo", "malformed", "429"]
)
async def test_no_retry_or_secret_leak(case, failure):
    c = case
    if failure == "redirect":
        c.send.side_effect = lambda req: httpx.Response(
            307, headers={"Location": "https://example.invalid/"}
        )
    elif failure == "timeout":
        c.send.side_effect = httpx.ReadTimeout(FAKE)
    elif failure == "wrong_model":
        c.reply["model"] = "other"
    elif failure == "echo":
        c.reply["choices"][0]["message"]["content"] = FAKE
    elif failure == "malformed":
        c.reply["choices"] = []
    else:
        c.send.side_effect = lambda req: httpx.Response(429, text=FAKE)
    with pytest.raises(BridgeError if failure == "429" else UncertainExecution) as err:
        await c.run()
    assert FAKE not in repr((err.value, vars(err.value), c.running.call_args))
    c.send.assert_called_once()
    c.ledger.assert_not_called()


async def test_closed_vault(case):
    case.resolver.return_value = None
    with pytest.raises(BridgeError, match="credential"):
        await case.run()
    case.send.assert_not_called()


async def test_preview_scoped_fixed_only(case):
    bridge = SimpleNamespace(
        agents=case.manager, security=SimpleNamespace(principal=lambda *_: case.principal)
    )
    result = await preview(bridge, "test", "groq", model=MODEL)
    assert result["catalog"]["models"][0]["local_agents"] == ["worker"]
    assert not result["free_candidates"] and not result["execution_started"]
    case.resolver.assert_not_called()
    case.send.assert_not_called()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"model": "auto"},
        {"api_key_env": "OTHER"},
        {"base_url": "https://example.invalid"},
        {"groq_allow_paid": True},
        {"bridge_tools": True},
    ],
)
def test_profile_restrictions(kwargs):
    with pytest.raises(ValidationError):
        AgentConfig(kind="groq_api", **{"model": MODEL, **kwargs})


async def test_unknown_spend_with_user_limit(case):
    case.gate.return_value["reason"] = "spend_unknown"
    with pytest.raises(BridgeError, match="daily spend"):
        await case.run()
    case.resolver.assert_not_called()
    case.send.assert_not_called()


async def test_usage_missing_is_uncertain(case):
    del case.reply["usage"]
    with pytest.raises(UncertainExecution):
        await case.run()
    case.send.assert_called_once()
    case.ledger.assert_not_called()


async def test_verified_free_profile_stays_fixed(case):
    for price in case.prices:
        price["amount"] = "0"
    case.manager.config.agents["worker"] = AgentConfig(kind="groq_api", model=MODEL)
    result = await case.run(model=None)
    assert result["evidence"]["selected_model"] == MODEL
    assert case.ledger.call_args.kwargs["tokens_in"] == 0
    case.send.assert_called_once()


async def test_no_access_on_unscoped_dispatch(case):
    with pytest.raises(BridgeError, match="TollGate"):
        await case.manager.run_agent({}, case.args, case.principal, case.running, AsyncMock())
    case.resolver.assert_not_called()
    case.send.assert_not_called()


@pytest.mark.parametrize("verdict", ["allow", "deny", "unknown", "disabled"])
async def test_fixed_preview_budget_does_not_dispatch_or_expose_details(case, verdict):
    bridge = SimpleNamespace(
        agents=case.manager, security=SimpleNamespace(principal=lambda *_: case.principal)
    )
    note = AsyncMock(
        return_value=None
        if verdict == "disabled"
        else {"decision": verdict, "reason": "private-detail"}
    )
    if verdict == "deny":
        note.side_effect = BridgeError("tollgate_budget_reached", "private-detail")
    case.manager.budget_note = note
    result = await preview(bridge, "test", "groq", model=MODEL)
    assert result["budget_by_agent"] == {"worker": verdict}
    assert "private-detail" not in json.dumps(result)
    note.assert_awaited_once_with("worker")
    case.principal.agents = []
    assert (await preview(bridge, "test", "groq", model=MODEL))["budget_by_agent"] == {}
    note.assert_awaited_once()
    case.resolver.assert_not_called()
    case.send.assert_not_called()
