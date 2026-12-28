import asyncio
import importlib
import json
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from test_openrouter_adapter import (
    _args,
    _callback,
    _fake_task_proxy,
    _function_response,
    _tollgate_catalog_reader,
    _tool_enabled_config,
)

from kirabridge.agent_manager.openrouter import OpenRouterAdapter, ScopedCredentials
from kirabridge.agent_manager.openrouter_budget import (
    BudgetDenied,
    OpenRouterBudgetGrant,
    TollGateOpenRouterDispatcher,
    _verified_cost,
)
from kirabridge.bridge_core.config import AgentConfig
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.configured_workflow import package_fingerprint
from kirabridge.model_router.credentials import CredentialIdentity, CredentialStatus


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
        return httpx.Response(
            200,
            json={
                "model": model,
                "id": f"test-gen-{len(sends)}",
                "usage": {"cost": "0.000006"},
                "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            },
        )

    reader = _tollgate_catalog_reader(model)

    async def read_provider(provider, model_ids):
        assert provider == "openrouter"
        result = await reader.read_openrouter(model_ids)
        result["models"][0]["capabilities"] = ["text"]
        return result

    adapter = OpenRouterAdapter(
        client_factory=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(send), **kw),
        model_catalog_reader=SimpleNamespace(read_provider=read_provider),
        scoped_credentials=ScopedCredentials(
            lambda task: CredentialIdentity("agent", "session-" + task["id"]),
            lambda *_: CredentialStatus.AVAILABLE,
        ),
        paid_dispatcher=dispatch,
    )

    def turn(name, *, pause=False, progress=_callback):
        config = AgentConfig(
            kind="openrouter_api",
            model=model,
            openrouter_fallback_models=[],
            openrouter_credential_routes={model: {"sources": [{"reference": refs[name]}]}},
            openrouter_credential_source="environment",
            openrouter_allow_paid=True,
            openrouter_paid_max_output_tokens=16,
            openrouter_paid_max_prompt_bytes=4096,
            openrouter_paid_max_cost_usd=Decimal("0.001"),
        )
        return adapter.execute(
            {"id": name, "principal": "local"},
            _args(pause_on_budget=pause),
            config,
            ["/tmp"],
            _callback,
            progress,
        )

    from kirabridge.agent_manager import tollgate_gate

    for missing in ("catalog_only", "reserve_after_denial", "wrong_signature"):
        with monkeypatch.context() as patch:
            if missing == "catalog_only":
                patch.setattr(tollgate_gate, "_local_budget_host", lambda: False)
            elif missing == "wrong_signature":
                patch.setattr(WorkflowControl, "reserve_after_denial", lambda self: None)
            else:
                patch.delattr(WorkflowControl, missing)
            before = control.status(scope)["budgets"]
            with pytest.raises(BridgeError) as refused:
                await turn("A")
            assert refused.value.code == "tollgate_required"
            assert not sends
            assert control.status(scope)["budgets"] == before

    results = await asyncio.gather(turn("A"), turn("B"), return_exceptions=True)
    assert sends in (["Bearer synthetic-key-A"], ["Bearer synthetic-key-B"]), results
    assert sum(isinstance(result, dict) and result["success"] for result in results) == 1
    assert [r.code for r in results if isinstance(r, BridgeError)] == ["tollgate_budget_denied"]
    (budget,) = control.status(scope)["budgets"]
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
    (budget,) = control.status(scope)["budgets"]
    assert budget["spent"] == 6 and budget["reserved"] == 0 and budget["available"] == 24

    # The in-flight adapter may explicitly continue the exact unsent subcall.
    # Prior turns remain in its context and need never be dispatched again.
    control.configure_budget(scope, "agent", "agent-budget", 6)
    paid_sends = []

    async def paid_send(reference):
        paid_sends.append(reference)
        return (
            b'{"model":"deepseek/deepseek-v4.1-flash","id":"continued","usage":{"cost":0.000004}}'
        )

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
    (budget,) = control.status(scope)["budgets"]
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

    # Make the second request cost more than the first by retaining a large tool result.
    tool_value = "prior-result-" + "x" * 8000
    proxy = _fake_task_proxy(
        monkeypatch,
        tool_result=SimpleNamespace(
            isError=False,
            structuredContent={"result": tool_value},
            content=[],
        ),
    )
    bodies = []

    def tool_provider(request):
        bodies.append(json.loads(request.content))
        if len(bodies) == 1:
            response = _function_response()
        else:
            assert len(bodies) == 2
            response = {
                "id": "tool-final",
                "choices": [
                    {"message": {"content": "finished"}, "finish_reason": "stop"},
                ],
            }
        response.update(model=model, usage={"cost": "0.000001"})
        return httpx.Response(200, json=response)

    async def read_tool_catalog(provider, model_ids):
        result = await read_provider(provider, model_ids)
        result["models"][0]["capabilities"].append("tools")
        return result

    tool_adapter = OpenRouterAdapter(
        bridge_config=object(),
        client_factory=lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(tool_provider), **kw
        ),
        model_catalog_reader=SimpleNamespace(
            read_provider=read_tool_catalog,
        ),
        scoped_credentials=adapter.scoped_credentials,
        paid_dispatcher=dispatch,
    )
    tool_task_id = "tool-task-with-existing-results"
    grants[tool_task_id] = grants[denied]
    tool_config = _tool_enabled_config(
        model=model,
        openrouter_fallback_models=[],
        openrouter_credential_routes={model: {"sources": [{"reference": refs[denied]}]}},
        openrouter_credential_source="environment",
        openrouter_allow_paid=True,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_prompt_bytes=16000,
        openrouter_max_tool_result_bytes=12000,
        openrouter_paid_max_cost_usd=Decimal("0.001"),
    )
    control.configure_budget(scope, "agent", "agent-budget", 220, authorize_increase=True)
    pause_ready.clear()
    task = asyncio.create_task(
        tool_adapter.execute(
            {"id": tool_task_id, "principal": "local"},
            _args(local_tools=True, mcp_operations=["file.write"], pause_on_budget=True),
            tool_config,
            ["/tmp"],
            _callback,
            observe,
        )
    )
    try:
        await asyncio.wait_for(pause_ready.wait(), timeout=5)
        assert len(bodies) == len(proxy["calls"]) == 1
        control.configure_budget(scope, "agent", "agent-budget", 900, authorize_increase=True)
        assert tool_adapter.resume_budget_pause(tool_task_id, evidence["pause_id"])["resumed"]
        assert (await asyncio.wait_for(task, timeout=5))["success"]
        tool_messages = [message for message in bodies[1]["messages"] if message["role"] == "tool"]
        assert len(bodies) == 2 and len(proxy["calls"]) == len(tool_messages) == 1
        assert tool_value in tool_messages[0]["content"]
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    "reply",
    [
        None,
        b'{"id":"unknown-cost","model":"deepseek/deepseek-v4.1-flash"}',
        b'{"id":"ambiguous-cost","model":"deepseek/deepseek-v4.1-flash","usage":{"cost":0.000006,"cost":0}}',
    ],
)
async def test_uncertain_paid_send_keeps_reservation_and_never_replays(
    monkeypatch, tmp_path, reply
):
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
    ref = "env:OPENROUTER_API_KEY_TEST"
    with closing(db.connect()) as conn:
        accounts.add_account(conn, "A", "openrouter", "api", credential_ref=ref)
    scope = WorkflowScope("project", "unconfirmed-job")
    control = WorkflowControl()
    control.configure_budget(scope, "agent", "agent-budget", 10)
    dispatch = TollGateOpenRouterDispatcher(
        SimpleNamespace(source_package_sha256=package_fingerprint(Path(tollgate.__file__).parent)),
        lambda *_: OpenRouterBudgetGrant(
            "project", "unconfirmed-job", "agent", "agent-budget", "A", ref
        ),
    )
    sends = []

    async def send(selected):
        sends.append(selected)
        if reply is None:
            raise OSError("synthetic response lost")
        return reply

    request = {
        "task": {"id": "test-task", "principal": "local"},
        "model": "deepseek/deepseek-v4.1-flash",
        "turn": 0,
        "quote_usd": Decimal("0.000010"),
        "request_hash": "a" * 64,
        "credential_identity": CredentialIdentity("agent", "kiros#1"),
        "selected_reference": ref,
        "send": send,
    }
    with pytest.raises(UncertainExecution) as unknown:
        await dispatch(**request)
    assert unknown.value.code == "provider_cost_unconfirmed"
    with pytest.raises(UncertainExecution) as duplicate:
        await dispatch(**request)
    assert duplicate.value.code == "provider_attempt_recorded"
    with pytest.raises(BudgetDenied):
        await dispatch(**{**request, "turn": 1})
    assert sends == [ref]
    (budget,) = WorkflowControl().status(scope)["budgets"]
    assert (budget["spent"], budget["reserved"], budget["available"]) == (0, 10, 0)


@pytest.mark.parametrize(
    ("cost", "microusd"),
    [
        ("0", 0),
        ("0.000001", 1),
        ("0.0000010000000000000000000000000000000001", 2),
        ("1e-1000038", 1),
    ],
)
def test_provider_cost_rounds_up_before_scaling(cost, microusd):
    model = "example/model"
    body = json.dumps({"id": "test-provider-id", "model": model, "usage": {"cost": cost}})
    amount, _ = _verified_cost(body, model)
    assert amount == microusd


@pytest.fixture(autouse=True)
def local_ledger_role(monkeypatch):
    monkeypatch.setattr("kirabridge.agent_manager.tollgate_gate._local_budget_host", lambda: True)


async def test_protected_worker_requires_live_vault_and_exact_budget(monkeypatch, tmp_path):
    tollgate = pytest.importorskip("tollgate")
    from uuid import uuid4

    from tollgate.accounting import accounts, db
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    from kirabridge.agent_manager import kiros_openrouter
    from kirabridge.bridge_core.config import OpenRouterWorkerBudget
    from kirabridge.bridge_core.models import digest

    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path))
    for name in ("GNOM_WS", "TOLLGATE_CONFIG", "GNOM_KEYS_CONFIG"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(
        importlib.import_module("tollgate.gateway.admit"),
        "admit",
        lambda *a, **k: SimpleNamespace(allowed=True),
    )
    ref = "4allpass:" + "ab" * 32
    model = "deepseek/deepseek-v4.1-flash"
    member_id, team_id = uuid4(), uuid4()
    with closing(db.connect()) as conn:
        accounts.add_account(conn, "A", "openrouter", "api", credential_ref=ref)
    scope = WorkflowScope("project", "job")
    control = WorkflowControl()
    control.configure_budget(scope, str(member_id), "budget", 12)
    lane = OpenRouterWorkerBudget(
        workspace_id=team_id,
        profile="routed",
        project_id="project",
        workflow_id="job",
        consumer_id="budget",
        accounts={"A": ref},
    )
    settings = SimpleNamespace(
        source_package_sha256=package_fingerprint(Path(tollgate.__file__).parent),
        openrouter_workers={member_id: lane},
    )
    config = AgentConfig(
        kind="openrouter_api",
        model=model,
        openrouter_fallback_models=[],
        openrouter_credential_routes={model: {"sources": [{"reference": ref}]}},
        openrouter_allow_paid=True,
        openrouter_paid_max_output_tokens=16,
        openrouter_paid_max_prompt_bytes=4096,
        openrouter_paid_max_cost_usd=Decimal("0.001"),
    )
    bridge = SimpleNamespace(
        config=SimpleNamespace(
            workflow_control=settings,
            agents={"routed": config},
            principals={"kiros": SimpleNamespace(agents=["routed"])},
        ),
        tasks=SimpleNamespace(credential_session=lambda *_: "s"),
    )
    member = dict(
        id=str(member_id),
        role="worker",
        cli="kiros",
        model=model,
        accessReference=dict(providerID="openrouter", accessID="A"),
    )
    team = dict(id=str(team_id), members=[member])
    row = dict(
        id="s",
        bridge_session="s",
        state="running",
        owner_confirmed=True,
        team_id=str(team_id),
        member_id=str(member_id),
        cli="kiros",
        pid=12,
        generation="b:12:1",
    )
    monkeypatch.setattr(
        kiros_openrouter, "process_generation", lambda _: dict(pid=12, boot="b", birth=1)
    )
    authority = kiros_openrouter.KirosOpenRouterAuthority(
        bridge, read_identity=lambda: ({"teams": [team]}, [row])
    )
    reader = _tollgate_catalog_reader(model)

    async def read_provider(provider, model_ids):
        result = await reader.read_openrouter(model_ids)
        result["models"][0]["capabilities"] = ["text"]
        return result

    adapter = OpenRouterAdapter(
        client_factory=lambda **kw: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: pytest.fail("unexpected HTTP")), **kw
        ),
        model_catalog_reader=SimpleNamespace(read_provider=read_provider),
    )
    authority.attach(adapter)
    calls = []

    async def send(**args):
        calls.append(args)
        return json.dumps(
            {
                "model": model,
                "id": "synthetic",
                "usage": {"cost": "0.000006"},
                "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
            }
        ).encode()

    task = dict(id="one", principal="kiros", args={"agent": "routed"})

    async def turn():
        return await adapter.execute(task, _args(), config, ["/tmp"], _callback, _callback)

    assert not authority.selectable_models("s", "routed")
    with pytest.raises(BridgeError):
        await turn()
    authority.executor = SimpleNamespace(available=lambda **kw: True, send=send)
    assert authority.selectable_models("s", "routed") == {model}
    from kirabridge.discovery import _scoped_openrouter_inventory

    async def catalog(ids):
        return await read_provider("openrouter", ids)

    bridge.agents = SimpleNamespace(tollgate_model_catalog=SimpleNamespace(read_openrouter=catalog))
    bridge.kiros_openrouter_authority = authority

    def inventory():
        return dict(
            id="routed",
            configured_model=model,
            selectable_models=[],
            blocked_models=[{"id": model, "paid": True}],
        )

    owner = inventory()
    await _scoped_openrouter_inventory(bridge, owner, None)
    assert owner["authentication_status"] == "session_required" and not owner["selectable_models"]
    worker = inventory()
    await _scoped_openrouter_inventory(bridge, worker, "s")
    assert worker["authentication_status"] == "verified" and not worker["blocked_models"]
    assert worker["selectable_models"][0]["id"] == model
    assert ref not in json.dumps(worker)
    assert (
        authority.worker_access(team_id, member_id, team, {"models": [model]})["profile"]
        == "routed"
    )
    member["role"] = "coordinator"
    assert not authority.selectable_models("s", "routed")
    member["role"] = "worker"
    assert (await turn())["success"]
    assert len(calls) == 1 and calls[0]["request_hash"] == digest(calls[0]["body"])
    assert calls[0]["grant"].account_id == "A" and calls[0]["session_id"] == "s"
    assert control.status(scope)["budgets"][0]["spent"] == 6
    with pytest.raises(BridgeError):
        await turn()
    assert len(calls) == 1
