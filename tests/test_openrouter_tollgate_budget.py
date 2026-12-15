import asyncio
import importlib

from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from kirabridge.agent_manager.openrouter_budget import (
    BudgetDenied,
    OpenRouterBudgetGrant,
    TollGateOpenRouterDispatcher,
)
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.configured_workflow import package_fingerprint
from kirabridge.agent_manager.openrouter import OpenRouterAdapter, ScopedCredentials
from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus
from kirabridge.bridge_core.config import AgentConfig
from test_openrouter_adapter import _args, _callback, _tollgate_catalog_reader


async def test_two_accounts_share_actor_budget(monkeypatch, tmp_path):
    tollgate = pytest.importorskip("tollgate")
    from tollgate.accounting import accounts, db
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path))
    for name in ("GNOM_WS", "TOLLGATE_CONFIG", "GNOM_KEYS_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        importlib.import_module("tollgate.gateway.admit"),
        "admit",
        lambda *args, **kwargs: SimpleNamespace(allowed=True),
    )
    fingerprint = package_fingerprint(Path(tollgate.__file__).parent)
    settings = SimpleNamespace(source_package_sha256=fingerprint)
    refs = {name: "env:OPENROUTER_API_KEY_" + name for name in ("A", "B")}
    with closing(db.connect()) as conn:
        for name, ref in refs.items():
            accounts.add_account(conn, name, "openrouter", "api", credential_ref=ref)
    scope = WorkflowScope("project", "existing-job")
    control = WorkflowControl()
    control.configure_budget(scope, "agent", "agent-budget", 12)
    grants = {
        name: OpenRouterBudgetGrant("project", "existing-job", "agent", "agent-budget", name, ref)
        for name, ref in refs.items()
    }
    dispatch = TollGateOpenRouterDispatcher(settings, lambda task, model: grants.get(task["id"]))
    sends = []
    model = "deepseek/deepseek-v4.1-flash"
    for name in ("A", "B"):
        monkeypatch.setenv("OPENROUTER_API_KEY_" + name, "synthetic-key-" + name)

    def send(request):
        sends.append(request.headers["Authorization"])
        return httpx.Response(200, json={
            "model": model, "id": f"test-gen-{len(sends)}", "usage": {"cost": "0.000006"},
            "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
        })

    reader = _tollgate_catalog_reader(model)

    async def read_provider(provider, model_ids):
        assert provider == "openrouter"
        result = await reader.read_openrouter(model_ids)
        result["models"][0]["capabilities"] = ["text"]
        return result

    adapter = OpenRouterAdapter(
        client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(send), **kw),
        model_catalog_reader=SimpleNamespace(read_provider=read_provider, read_openrouter=reader.read_openrouter),
        scoped_credentials=ScopedCredentials(lambda task: CredentialIdentity("agent", "session-" + task["id"]), lambda *_: CredentialStatus.AVAILABLE),
        paid_dispatcher=dispatch,
    )

    def turn(name, *, pause=False, progress=_callback):
        config = AgentConfig(
            kind="openrouter_api", model=model, openrouter_fallback_models=[],
            openrouter_credential_routes={model: {"sources": [{"reference": refs[name]}]}},
            openrouter_credential_source="environment", openrouter_allow_paid=True,
            openrouter_paid_max_output_tokens=16, openrouter_paid_max_prompt_bytes=4096,
            openrouter_paid_max_cost_usd=Decimal("0.001"),
        )
        return adapter.execute(
            {"id": name, "principal": "local"},
            _args(pause_on_budget=pause),
            config, ["/tmp"], _callback, progress,
        )

    results = await asyncio.gather(turn("A"), turn("B"), return_exceptions=True)
    assert sends in (["Bearer synthetic-key-A"], ["Bearer synthetic-key-B"])
    assert sum(isinstance(result, dict) and result["success"] for result in results) == 1
    assert [r.code for r in results if isinstance(r, BridgeError)] == ["tollgate_budget_denied"]
    budget, = control.status(scope)["budgets"]
    assert budget["spent"] == 6 and budget["reserved"] == 0 and budget["available"] == 6

    winner = "A" if sends[0].endswith("-A") else "B"
    denied = "B" if winner == "A" else "A"
    control.configure_budget(scope, "agent", "agent-budget", 30, authorize_increase=True)

    with pytest.raises(BridgeError, match="TollGate denied") as refusal:
        await turn(denied)
    assert refusal.value.code == "tollgate_budget_denied"
    with pytest.raises(UncertainExecution, match="already reached dispatch"):
        await turn(winner)
    assert sends == [f"Bearer synthetic-key-{winner}"]
    budget, = control.status(scope)["budgets"]
    assert budget["spent"] == 6 and budget["reserved"] == 0 and budget["available"] == 24

    # The in-flight adapter may explicitly continue the exact unsent subcall.
    # Prior turns remain in its context and need never be dispatched again.
    control.configure_budget(scope, "agent", "agent-budget", 6)
    paid_sends = []

    async def paid_send(reference):
        paid_sends.append(reference)
        return b'{"model":"deepseek/deepseek-v4.1-flash","id":"continued","usage":{"cost":0.000004}}'

    request = dict(
        task={"id": denied, "principal": "local"},
        model=model,
        turn=2,
        quote_usd=Decimal("0.000010"),
        request_hash="a" * 64,
        credential_identity=CredentialIdentity("agent", "session-" + denied),
        selected_reference=refs[denied],
        send=paid_send,
    )

    with pytest.raises(BudgetDenied) as paused:
        await dispatch(**request)
    assert not paid_sends
    control.configure_budget(scope, "agent", "agent-budget", 30, authorize_increase=True)
    for changes in ({"turn": 3}, {"request_hash": "b" * 64}):
        with pytest.raises(BridgeError) as changed:
            await dispatch(**{**request, **changes}, resume_after=paused.value)
        assert changed.value.code == "tollgate_required"
    assert not paid_sends

    await dispatch(**request, resume_after=paused.value)
    with pytest.raises(UncertainExecution, match="already reached dispatch"):
        await dispatch(**request, resume_after=paused.value)
    assert paid_sends == [refs[denied]]
    budget, = control.status(scope)["budgets"]
    assert (budget["spent"], budget["reserved"]) == (10, 0)

    control.configure_budget(scope, "agent", "agent-budget", 10)
    pause_ready = asyncio.Event()
    evidence = {}

    async def observe(event):
        if event["event"] == "tollgate_budget_paused":
            evidence.update(event)
            pause_ready.set()

    task_id = "paused-live-task"
    refs[task_id] = refs[denied]
    grants[task_id] = grants[denied]
    task = asyncio.create_task(turn(task_id, pause=True, progress=observe))
    try:
        await asyncio.wait_for(pause_ready.wait(), timeout=5)
        assert not task.done()
        with pytest.raises(BridgeError, match="no longer available"):
            adapter.resume_budget_pause(task_id, "stale")
        control.configure_budget(scope, "agent", "agent-budget", 30, authorize_increase=True)
        assert adapter.resume_budget_pause(task_id, evidence["pause_id"])["resumed"]
        with pytest.raises(BridgeError, match="no longer available"):
            adapter.resume_budget_pause(task_id, evidence["pause_id"])
        assert (await asyncio.wait_for(task, timeout=5))["success"]
        assert sends == [f"Bearer synthetic-key-{winner}", f"Bearer synthetic-key-{denied}"]
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
