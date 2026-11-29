import pytest
from conftest import submit
from test_agents import agent_request, fake_cli

from kirabridge.agent_manager.claude_acp import CLAUDE_ACP_NAME, CLAUDE_ACP_VERSION
from kirabridge.bridge_core.config import AgentConfig


@pytest.mark.parametrize(
    ("mode", "expected_state", "error"),
    [
        ("ok", "completed", None),
        ("version", "unknown", "agent_version"),
        ("permission-mode", "unknown", "agent_tools_denied"),
        ("no-text", "unknown", "agent_unconfirmed"),
        ("setup-text", "completed", None),
        ("setup-text-only", "unknown", "agent_unconfirmed"),
    ],
)
async def test_claude_acp_fresh_text_turn(bridge, config, tmp_path, mode, expected_state, error):
    wire = tmp_path / "claude-acp-methods"
    profile = AgentConfig(
        kind="claude_acp",
        model="haiku",
        executable=fake_cli(
            tmp_path,
            f"""
import json
import os
import sys

mode = {mode!r}
with open({str(wire)!r}, "w") as wire:
    for line in sys.stdin:
        msg = json.loads(line)
        method, params = msg["method"], msg["params"]
        print(method, file=wire, flush=True)
        if method == "initialize":
            assert params == {{"protocolVersion": 1, "clientCapabilities": {{}}}}
            assert os.environ["CLAUDE_AGENT_ACP_PROTOCOL"] == "v1"
            result = {{"protocolVersion": 1, "agentInfo": {{
                "name": {CLAUDE_ACP_NAME!r},
                "version": "0.999.0" if mode == "version" else {CLAUDE_ACP_VERSION!r},
            }}}}
        elif method == "session/new":
            assert params["cwd"] == os.getcwd() and os.listdir(params["cwd"]) == []
            assert params["cwd"] != {config.principals["local"].roots[0]!r}
            assert params["mcpServers"] == []
            assert params["configOptions"] == [
                {{"configId": "mode", "value": "default"}},
                {{"configId": "model", "value": "haiku"}},
            ]
            options = params["_meta"]["claudeCode"]["options"]
            assert options["tools"] == options["settingSources"] == []
            assert options["settings"] == {{"disableAllHooks": True}}
            assert options["allowDangerouslySkipPermissions"] is False
            assert options["persistSession"] is False and options["strictMcpConfig"] is True
            assert "safe-mode" in options["extraArgs"]
            current_mode = "auto" if mode == "permission-mode" else "default"
            result = {{"sessionId": "claude-acp-test",
                      "modes": {{"currentModeId": current_mode}},
                      "configOptions": [{{"id": "model", "currentValue": "haiku"}}]}}
            if mode.startswith("setup-text"):
                response = {{"jsonrpc": "2.0", "id": msg["id"], "result": result}}
                setup = {{"jsonrpc": "2.0", "method": "session/update", "params": {{
                    "sessionId": "claude-acp-test",
                    "update": {{"sessionUpdate": "agent_message_chunk", "messageId": "reply",
                    "chunkIndex": 0, "content": {{"type": "text", "text": "setup text"}}}}
                }}}}
                print(json.dumps(response) + "\\n" + json.dumps(setup), flush=True)
                continue
        elif method == "session/prompt":
            assert params["sessionId"] == "claude-acp-test"
            prompt = params["prompt"][0]["text"]
            assert "@" not in prompt and json.loads(prompt.splitlines()[-1]) == "/literal @file"
            asked = {{"jsonrpc": "2.0", "id": "permission", "method":
                     "session/request_permission", "params": {{"sessionId": "claude-acp-test"}}}}
            print(json.dumps(asked), flush=True)
            permission = json.loads(sys.stdin.readline())
            assert permission["result"] == {{"outcome": {{"outcome": "cancelled"}}}}
            if mode not in {{"no-text", "setup-text-only"}}:
                print(json.dumps({{"jsonrpc": "2.0", "method": "session/update", "params": {{
                    "sessionId": "claude-acp-test",
                    "update": {{"sessionUpdate": "agent_message_chunk", "messageId": "reply",
                    "chunkIndex": 0,
                    "content": {{"type": "text", "text": "fixture Claude reply"}}}}
                }}}}), flush=True)
            result = {{"stopReason": "end_turn"}}
        else:
            raise AssertionError(method)
        print(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": result}}), flush=True)
""",
        ),
    )
    config.agents["claude_acp"] = profile
    config.principals["local"].agents.append("claude_acp")
    value = agent_request(config, name="claude_acp")
    value.arguments["prompt"] = "/literal @file"
    submit(bridge, value)
    async with bridge:
        final = await bridge.tasks.wait("local", value.task_id)
        states = [event["state"] for event in bridge.events("local", value.task_id)["events"]]
    assert final["state"] == expected_state
    methods = wire.read_text().splitlines()
    if mode == "version":
        assert methods == ["initialize"]
    elif mode == "permission-mode":
        assert methods == ["initialize", "session/new"]
    else:
        assert methods == ["initialize", "session/new", "session/prompt"]
    if error:
        assert final["error"]["code"] == error
        assert "running" not in states
    else:
        assert final["result"]["text"] == "fixture Claude reply"
        assert states.count("running") == 1
        evidence = final["result"]["evidence"]
        assert evidence["version"] == CLAUDE_ACP_VERSION
        assert evidence["session_id"] == "claude-acp-test"
        assert evidence["session_model_id"] == "haiku"
        assert evidence["local_tools_enabled"] is evidence["mcp_servers_enabled"] is False
        assert profile.api_key_env == ""


async def test_claude_acp_rejects_local_tools_before_launch(bridge, config, tmp_path):
    config.agents["claude_acp"] = AgentConfig(
        kind="claude_acp", executable=fake_cli(tmp_path, "raise AssertionError('must not launch')")
    )
    config.principals["local"].agents.append("claude_acp")
    value = agent_request(config, name="claude_acp")
    value.arguments["local_tools"] = True
    submit(bridge, value)
    async with bridge:
        final = await bridge.tasks.wait("local", value.task_id)
    assert final["state"] == "failed"
    assert final["error"]["code"] == "agent_tools_denied"
    assert final["started"] is None
