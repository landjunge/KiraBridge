import sys
from types import ModuleType
from unittest.mock import Mock

import pytest

from kirabridge.agent_manager import tollgate_gate
from kirabridge.bridge_core.models import BridgeError, UncertainExecution


def test_freeze_honors_override_and_checks_persisted_state(monkeypatch):
    freeze = ModuleType("tollgate.freeze")
    state = {
        "source": "env",
        "frozen": False,
        "config_corrupt": False,
        "allow_system_when_frozen": True,
    }
    freeze.freeze_status = Mock(side_effect=lambda *, create_missing: dict(state))
    freeze.set_frozen = Mock()
    monkeypatch.setitem(sys.modules, freeze.__name__, freeze)
    monkeypatch.setattr(tollgate_gate, "load_pinned_tollgate", Mock())

    with pytest.raises(BridgeError) as error:
        tollgate_gate.admission_state(None, frozen=True)
    assert error.value.code == "tollgate_admission_not_writable"
    freeze.set_frozen.assert_not_called()

    state["source"] = "config"
    with pytest.raises(UncertainExecution):
        tollgate_gate.admission_state(None, frozen=True)
    assert freeze.freeze_status.call_count == 3
    freeze.freeze_status.assert_called_with(create_missing=False)
    freeze.set_frozen.assert_called_once()

    state["frozen"] = True
    assert tollgate_gate.admission_state(None, frozen=True)["changed"] is False
    freeze.set_frozen.assert_called_once()


async def test_read_grant_cannot_freeze(bridge, monkeypatch):
    admission = Mock()
    monkeypatch.setattr(tollgate_gate, "admission_state", admission)
    operation = "tollgate.admission.set_frozen"
    bridge.config.principals["other"].capabilities.remove(operation)

    async def evidence(_):
        pass

    with pytest.raises(BridgeError):
        await bridge._execute_operation(
            {"operation": operation, "args": {"frozen": True}, "principal": "other"},
            evidence,
            evidence,
        )
    admission.assert_not_called()
