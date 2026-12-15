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
