"""Public MCP worker-budget contract against an isolated, fingerprinted TollGate."""

from pathlib import Path
from uuid import uuid4

import pytest
from conftest import request

from kirabridge.bridge_core.config import AgentConfig, OpenRouterWorkerBudget
from kirabridge.configured_workflow import package_fingerprint
from kirabridge.mcp_gateway.client import MCPClientPool, Peer

pytest_plugins = ("test_mcp",)


@pytest.mark.parametrize("binding_change", ["workflow", "account"])
async def test_worker_budget_mcp_requires_approval_and_never_reapplies_the_write(
    http_bridge,
    monkeypatch,
    tmp_path,
    binding_change,
):
    tollgate = pytest.importorskip("tollgate")
    from tollgate.workflow_control import WorkflowControl, WorkflowScope

    monkeypatch.setenv("TOLLGATE_HOME", str(tmp_path / "tollgate"))
    for name in ("GNOM_WS", "TOLLGATE_CONFIG", "GNOM_KEYS_CONFIG"):
        monkeypatch.delenv(name, raising=False)

    bridge, endpoint = http_bridge
    workspace, member = uuid4(), uuid4()
    ids = {"workspace_id": str(workspace), "member_id": str(member)}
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
    bridge.config.principals["local"].approval_mode = "automatic"
    scope = WorkflowScope("fixture-project", "existing-housekeeper-order")
    control = WorkflowControl()

    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))

        status_request = request("tollgate.worker_budget.status", ids, task_id="read-worker-budget")
        read = await clients.call("local", "task_request", {"request": status_request.model_dump()})
        assert read.structuredContent["approval_required"] is False
        observed = await bridge.tasks.wait("local", status_request.task_id, timeout=5)
        assert observed["state"] == "completed", observed
        assert observed["result"]["budget"] is None
        binding = observed["result"]["binding"]

        bridge.config.principals["local"].approval_mode = "manual"
        update = request(
            "tollgate.worker_budget.set_limit",
            {
                **ids,
                "expected_binding": binding,
                "limit_microusd": 10_000_000,
            },
            task_id="set-worker-budget",
        )
        change = {"request": update.model_dump()}
        waiting = (await clients.call("local", "task_request", change)).structuredContent
        assert waiting["approval_required"] is True
        assert waiting["state"] == "created"
        assert control.status(scope)["budgets"] == []

        token = bridge.security.grant("local", update)
        submit = {**change, "approval": token}
        await clients.call("local", "task_submit", submit)
        result = await bridge.tasks.wait("local", update.task_id, timeout=5)
        assert result["state"] == "completed", result
        readback = (
            await clients.call("local", "task_get", {"task_id": update.task_id})
        ).structuredContent
        assert readback["result"]["budget"]["limit"] == 10_000_000
        before_replay = control.status(scope)
        assert before_replay["budgets"][0]["actor_id"] == str(member)
        assert before_replay["budgets"][0]["spent"] == 0
        receipt = (await clients.call("local", "task_request", change)).structuredContent
        assert receipt["id"] == update.task_id and receipt["state"] == "completed"
        assert control.status(scope) == before_replay

        stale = request(
            "tollgate.worker_budget.set_limit",
            {
                **ids,
                "expected_binding": binding,
                "limit_microusd": 5_000_000,
            },
            task_id="stale-worker-budget",
        )
        stale_request = {"request": stale.model_dump()}
        waiting = (await clients.call("local", "task_request", stale_request)).structuredContent
        assert waiting["state"] == "created"
        stale_token = bridge.security.grant("local", stale)
        if binding_change == "workflow":
            settings.openrouter_workers[member].workflow_id = "reassigned-order"
        else:
            settings.openrouter_workers[member].accounts["B"] = "env:OPENROUTER_API_KEY_C"
        await clients.call("local", "task_submit", {**stale_request, "approval": stale_token})
        refused = await bridge.tasks.wait("local", stale.task_id, timeout=5)
        assert refused["state"] == "failed"
        assert refused["error"]["code"] == "tollgate_worker_budget_changed"
        assert control.status(scope) == before_replay
        assert control.status(WorkflowScope("fixture-project", "reassigned-order"))["budgets"] == []

        if binding_change == "account":
            refresh = request("tollgate.worker_budget.status", ids, task_id="refresh-worker-budget")
            await clients.call(
                "local",
                "task_submit",
                {
                    "request": refresh.model_dump(),
                    "approval": bridge.security.grant("local", refresh),
                },
            )
            current = await bridge.tasks.wait("local", refresh.task_id, timeout=5)
            assert current["state"] == "completed", current.get("error")
            assert current["result"]["binding"] != binding
            assert current["result"]["budget"] == before_replay["budgets"][0]

            renewed = request(
                "tollgate.worker_budget.set_limit",
                {
                    **ids,
                    "expected_binding": current["result"]["binding"],
                    "limit_microusd": 5_000_000,
                },
                task_id="renewed-worker-budget",
            )
            await clients.call(
                "local",
                "task_submit",
                {
                    "request": renewed.model_dump(),
                    "approval": bridge.security.grant("local", renewed),
                },
            )
            changed = await bridge.tasks.wait("local", renewed.task_id, timeout=5)
            assert changed["state"] == "completed", changed.get("error")
            assert control.status(scope)["budgets"] == [
                {**before_replay["budgets"][0], "limit": 5_000_000, "available": 5_000_000},
            ]


@pytest.fixture(autouse=True)
def local_ledger_role(monkeypatch):
    monkeypatch.setattr("kirabridge.agent_manager.tollgate_gate._local_budget_host", lambda: True)
