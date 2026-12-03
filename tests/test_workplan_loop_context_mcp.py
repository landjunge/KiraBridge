from contextlib import asynccontextmanager

import pytest

from kirabridge.bridge_core.config import NativeCodexBinding, WorkplanScope
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.server import create_server


class FakeHost:
    def __init__(self, binding, workspace):
        self.binding = binding
        self.workspace = workspace
        self.connections = 0
        self.observed = {
            "thread_id": binding.thread_id,
            "session_id": binding.session_id,
            "thread_cwd": workspace,
            "operation": "turn/steer",
            "expected_turn_id": "observed-turn",
        }
        self.failure = None
        self.on_observe = None
        self.rpc = object()

    @asynccontextmanager
    async def connection(self, binding):
        assert binding == self.binding
        self.connections += 1
        yield self.rpc, "observed-generation"

    async def observe(self, rpc, generation, binding, *, cwd):
        assert rpc is self.rpc
        assert generation == "observed-generation"
        assert binding == self.binding
        assert cwd == self.workspace
        if self.failure:
            raise self.failure
        if self.on_observe:
            self.on_observe()
        return self.observed


@pytest.fixture
def configured_context(bridge, tmp_path, monkeypatch):
    config = bridge.config
    workspace = str(tmp_path.resolve())
    binding = NativeCodexBinding(
        thread_id="11111111-1111-1111-1111-111111111111",
        session_id="22222222-2222-2222-2222-222222222222",
        codex_home=workspace,
        host_executable=f"{workspace}/codex",
        source="cli",
    )
    config.visible_handoffs.native_codex = binding
    config.threaddesk.enabled = True
    config.threaddesk.storage = "json"
    config.threaddesk.workspace = workspace
    config.workplan_loop.cli["codex"] = WorkplanScope(
        workspace=workspace,
        threaddesk_workspace=workspace,
        whiteboard_id="workplan-board",
        thread_id=binding.thread_id,
        session_id=binding.session_id,
    )
    policy = config.principals["local"]
    policy.capabilities = ["session.inspect", "threaddesk.read"]
    host = FakeHost(binding, workspace)
    monkeypatch.setattr(bridge.message_receiver.direct, "codex_host", host)
    return config, host


async def test_context_gateway_returns_only_observed_ids(bridge, configured_context):
    _, host = configured_context
    server = create_server(bridge)
    tool = next(tool for tool in await server.list_tools() if tool.name == "workplan_loop_context")
    assert tool.annotations.readOnlyHint
    _, result = await server.call_tool("workplan_loop_context", {})
    assert result == {
        "turn_id": "observed-turn",
        "thread_id": host.binding.thread_id,
        "session_id": host.binding.session_id,
        "whiteboard_id": "workplan-board",
    }
    assert host.connections == 1


@pytest.mark.parametrize(
    ("case", "code", "connections"),
    [
        ("denied_session", "forbidden", 0),
        ("denied_board", "forbidden", 0),
        ("unconfigured", "workplan_scope_unavailable", 0),
        ("idle", "workplan_turn_not_active", 1),
        ("empty_turn", "workplan_turn_not_active", 1),
        ("wrong_cwd", "workplan_scope_changed", 1),
        ("wrong_session", "workplan_scope_changed", 1),
        ("changed_scope", "workplan_scope_unavailable", 1),
        ("host_refused", "native_codex_target_changed", 1),
    ],
)
async def test_context_gateway_never_guesses_or_leaks_ids(
    bridge, configured_context, case, code, connections
):
    config, host = configured_context
    if case == "denied_session":
        config.principals["local"].capabilities.remove("session.inspect")
    elif case == "denied_board":
        config.principals["local"].capabilities.remove("threaddesk.read")
    elif case == "unconfigured":
        config.workplan_loop.cli.clear()
    elif case == "idle":
        host.observed.update(operation="turn/start", expected_turn_id=None)
    elif case == "empty_turn":
        host.observed["expected_turn_id"] = ""
    elif case == "wrong_cwd":
        host.observed["thread_cwd"] = "/another-workspace"
    elif case == "wrong_session":
        host.observed["session_id"] = "another-session"
    elif case == "changed_scope":
        host.on_observe = config.workplan_loop.cli.clear
    elif case == "host_refused":
        host.failure = BridgeError("native_codex_target_changed", "Native target changed")

    _, result = await create_server(bridge).call_tool("workplan_loop_context", {})
    assert result.keys() == {"error"}
    assert result["error"]["code"] == code
    assert host.connections == connections
