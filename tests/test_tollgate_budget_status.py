import sys
from types import ModuleType
from unittest.mock import Mock

import pytest

from kirabridge.agent_manager import tollgate_gate
from kirabridge.bridge_core.models import BridgeError


async def test_budget_status_checks_bridge_grant_and_tollgate_pin(bridge, monkeypatch):
    snapshot = {"initialized": True, "policies": []}
    read = Mock(return_value=snapshot)
    module = ModuleType("tollgate.mcp_accounting")
    module.budget_status = read
    monkeypatch.setitem(sys.modules, "tollgate.mcp_accounting", module)
    load = Mock()
    monkeypatch.setattr(tollgate_gate, "load_pinned_tollgate", load)

    task = {"operation": "tollgate.budget.status", "args": {}, "principal": "other"}

    async def evidence(_):
        pass

    bridge.config.principals["other"].capabilities.remove(task["operation"])
    with pytest.raises(BridgeError):
        await bridge._execute_operation(task, evidence, evidence)
    load.assert_not_called()
    read.assert_not_called()

    task["principal"] = "local"
    load.side_effect = ValueError("unapproved source")
    with pytest.raises(BridgeError, match="Pinned TollGate budget support is unavailable"):
        await bridge._execute_operation(task, evidence, evidence)
    read.assert_not_called()

    load.side_effect = None
    assert await bridge._execute_operation(task, evidence, evidence) == snapshot
    load.assert_called_with(bridge.config.workflow_control)
    read.assert_called_once_with()


async def test_budget_write_requires_separate_capability_and_strict_amount(bridge, monkeypatch):
    from pydantic import ValidationError

    operation = "tollgate.budget.set_policy"
    write = Mock(return_value={"policy_id": 7})
    monkeypatch.setattr(tollgate_gate, "write_budget_policy", write)
    task = {
        "operation": operation,
        "principal": "other",
        "args": {"scope": "global", "limit_microusd": 1000},
    }

    async def evidence(_):
        pass

    bridge.config.principals["other"].capabilities.remove(operation)
    with pytest.raises(BridgeError):
        await bridge._execute_operation(task, evidence, evidence)
    write.assert_not_called()

    task["principal"] = "local"
    task["args"]["limit_microusd"] = True
    with pytest.raises(ValidationError):
        await bridge._execute_operation(task, evidence, evidence)
    write.assert_not_called()

    task["args"]["limit_microusd"] = 1000
    assert await bridge._execute_operation(task, evidence, evidence) == {"policy_id": 7}
    write.assert_called_once_with(
        bridge.config.workflow_control,
        {
            "scope": "global",
            "limit_microusd": 1000,
            "scope_id": "",
            "window": "month",
            "warn_ratio": 0.8,
            "mode": "warn",
        },
    )


def test_pinned_accounting_controls_leave_worker_workflow_budget_intact(monkeypatch, tmp_path):
    from pathlib import Path
    from types import SimpleNamespace

    from kirabridge.configured_workflow import package_fingerprint

    tollgate = pytest.importorskip("tollgate")
    from tollgate.app_config import load_config
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path))
    for key in (
        "GNOM_WS",
        "TOLLGATE_CONFIG",
        "GNOM_KEYS_CONFIG",
        "TOLLGATE_FROZEN",
        "TOLLGATE_ADMISSION_FROZEN",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = SimpleNamespace(
        source_package_sha256=package_fingerprint(Path(tollgate.__file__).parent)
    )
    assert tollgate_gate.read_budget_status(settings) == {"initialized": False, "policies": []}
    assert not list(tmp_path.iterdir())

    scope = WorkflowScope("fixture-project", "fixture-workflow")
    control = WorkflowControl()
    control.configure_budget(scope, "fixture-actor", "fixture-consumer", 25)
    worker_budget = control.status(scope)
    assert worker_budget["budgets"][0]["limit"] == 25
    monkeypatch.setattr(tollgate_gate, "_local_budget_host", lambda: False)
    with pytest.raises(BridgeError) as catalog:
        tollgate_gate.write_budget_policy(settings, {"scope": "global", "limit_microusd": 1000})
    assert catalog.value.code == "tollgate_catalog_only"
    assert not tollgate_gate.read_budget_status(settings)["initialized"]
    monkeypatch.setattr(tollgate_gate, "_local_budget_host", lambda: True)
    accounting = tollgate_gate.write_budget_policy(
        settings,
        {
            "scope": "global",
            "limit_microusd": 1000,
        },
    )
    status = tollgate_gate.read_budget_status(settings)
    assert status["initialized"] is True
    assert len(status["policies"]) == 1
    assert accounting["limit_microusd"] == 1000

    load_config()
    assert tollgate_gate.admission_state(settings, frozen=True)["frozen"] is True
    assert tollgate_gate.admission_state(settings)["frozen"] is True
    assert tollgate_gate.admission_state(settings, frozen=False)["frozen"] is False
    assert tollgate_gate.read_budget_status(settings) == status
    assert control.status(scope) == worker_budget


async def test_worker_budget_control_binds_exact_configured_workspace_and_actor(
    bridge,
    monkeypatch,
    tmp_path,
):
    from pathlib import Path
    from uuid import uuid4

    from kirabridge.bridge_core.config import AgentConfig, OpenRouterWorkerBudget
    from kirabridge.configured_workflow import package_fingerprint

    tollgate = pytest.importorskip("tollgate")
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path))
    for key in ("GNOM_WS", "TOLLGATE_CONFIG", "GNOM_KEYS_CONFIG"):
        monkeypatch.delenv(key, raising=False)

    workspace, member = uuid4(), uuid4()
    settings = bridge.config.workflow_control
    settings.source_package_sha256 = package_fingerprint(Path(tollgate.__file__).parent)
    settings.openrouter_workers[member] = OpenRouterWorkerBudget(
        workspace_id=workspace,
        profile="fixture-router",
        project_id="fixture-project",
        workflow_id="existing-housekeeper-order",
        consumer_id="housekeeper-budget",
        accounts={"B": "env:OPENROUTER_API_KEY_B"},
    )
    bridge.config.agents["fixture-router"] = AgentConfig(kind="openrouter_api")
    ids = {"workspace_id": str(workspace), "member_id": str(member)}

    async def evidence(_):
        pass

    async def operation(action, arguments, principal="local"):
        return await bridge._execute_operation(
            {
                "operation": "tollgate.worker_budget." + action,
                "args": arguments,
                "principal": principal,
            },
            evidence,
            evidence,
        )

    monkeypatch.setattr(tollgate_gate, "_local_budget_host", lambda: False)
    with pytest.raises(BridgeError) as catalog:
        await operation("status", ids)
    assert catalog.value.code == "tollgate_catalog_only"
    monkeypatch.setattr(tollgate_gate, "_local_budget_host", lambda: True)
    read = await operation("status", ids)
    assert read["budget"] is None
    assert "OPENROUTER_API_KEY" not in repr(read)
    wanted = {**ids, "expected_binding": read["binding"], "limit_microusd": 10_000_000}
    lane = settings.openrouter_workers[member]
    with monkeypatch.context() as patch:
        patch.setattr(tollgate_gate, "_local_budget_host", lambda: False)
        with pytest.raises(BridgeError) as refused:
            await operation("set_limit", wanted)
        assert refused.value.code == "tollgate_catalog_only"
    with monkeypatch.context() as patch:
        patch.setitem(lane.accounts, "duplicate", next(iter(lane.accounts.values())))
        with pytest.raises(BridgeError) as refused:
            await operation("set_limit", wanted)
        assert refused.value.code == "tollgate_worker_budget_unbound"
    assert (await operation("status", ids))["budget"] is None
    bridge.config.principals["other"].capabilities.remove("tollgate.worker_budget.set_limit")
    with pytest.raises(BridgeError):
        await operation("set_limit", wanted, "other")
    with pytest.raises(BridgeError) as error:
        await operation("set_limit", {**wanted, "workspace_id": str(uuid4())})
    assert error.value.code == "tollgate_worker_budget_unbound"

    settings.openrouter_workers[member].workflow_id = "other-workflow"
    with pytest.raises(BridgeError) as error:
        await operation("set_limit", wanted)
    assert error.value.code == "tollgate_worker_budget_changed"
    settings.openrouter_workers[member].workflow_id = "existing-housekeeper-order"
    assert (await operation("status", ids))["budget"] is None

    approved = await operation("set_limit", wanted)
    assert approved["budget"]["limit"] == 10_000_000
    assert approved["budget"]["reserved"] == approved["budget"]["spent"] == 0
    assert approved["budget"]["actor_id"] == str(member)
    assert await operation("status", ids) == approved
    assert tollgate_gate.read_budget_status(settings) == {"initialized": False, "policies": []}
    assert not WorkflowControl().status(WorkflowScope("fixture-project", "other-workflow"))[
        "budgets"
    ]

    with pytest.raises(BridgeError) as error:
        await operation("set_limit", {**wanted, "limit_microusd": 20_000_000})
    assert error.value.code == "tollgate_worker_budget_refused"
    assert await operation("status", ids) == approved
