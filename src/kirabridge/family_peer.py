"""Fixed, read-only SSH probe. No client-supplied code, paths, credentials or job IDs."""

import asyncio
import json
from pathlib import Path

from kirabridge.bridge_core.config import load_config
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.permissions import decision


async def agent_running(pool):
    try:
        response = await asyncio.wait_for(
            pool.call("daemon", "task_list", {"state": "running", "limit": 1000}), 2
        )
        return not response.isError and any(
            row.get("state") == "running" and row.get("operation") == "agent.execute"
            for row in response.structuredContent["tasks"]
        )
    except Exception:
        # Older endpoints may only permit health. Never infer activity from a login.
        return False


async def inspect_service(config, inventory=False):
    policy = config.principals["local"]
    async with MCPClientPool(call_timeout=6) as pool:
        await pool.connect(peer(config, "local"))
        response = await pool.call(
            "daemon", "bridge_health", {"observe_terminals": False, "include_diagnostics": False}
        )
        health = response.structuredContent
        if response.isError or not health or not health.get("version"):
            raise ValueError("unverified service")
        data = {"state": "online", "version": health["version"]}
        if not inventory and "task.read" in policy.capabilities and await agent_running(pool):
            data["state"] = "agent_working"
        if inventory:
            data["profiles"] = {}
            data["capabilities"] = policy.capabilities
            if decision(config, "local", "agent.execute")["authorized"]:
                response = await pool.call("daemon", "agent_inventory", {})
                if not response.isError:
                    for item in response.structuredContent["agents"]:
                        if (
                            item["id"] in policy.agents
                            and item.get("executable_runnable")
                            and item.get("adapter_available")
                        ):
                            data["profiles"][item["id"]] = item.get("configured_model")
        return data


if __name__ == "__main__":
    import sys

    config = load_config(str(Path.home() / ".config/kirabridge/config.toml"))
    print(json.dumps(asyncio.run(inspect_service(config, sys.stdin.buffer.read(2) == b"1"))))
