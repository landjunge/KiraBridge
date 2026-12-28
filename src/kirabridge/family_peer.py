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


def may_inspect(config):
    return all(
        decision(config, "local", op)["authorized"] for op in ("team.read", "session.inspect")
    )


async def server_agents(pool):
    response = await pool.call("daemon", "team_list", {})
    if response.isError:
        raise ValueError("team list unavailable")
    agents = []
    for team in response.structuredContent["teams"]:
        if team.get("members", {}).get("local", {}).get("active") is not True:
            continue
        result = await pool.call("daemon", "team_kiros_sessions", {"team_id": team["id"]})
        if result.isError:
            raise ValueError("session inventory unavailable")
        data = result.structuredContent
        if "error" in data or data.get("team_id") != team["id"]:
            raise ValueError("unconfirmed team")
        if data.get("source_status") != "observed":
            if data.get("reason") == "kiros_team_unlinked":
                continue
            raise ValueError("unavailable session inventory")
        for profile in data["profiles"]:
            agents.append(
                {
                    "team": team["id"],
                    **{k: profile.get(k) for k in ("name", "cli", "model", "state")},
                }
            )
    return agents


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
        if inventory == "agents":
            if not may_inspect(config):
                raise PermissionError
            return {"agents": await server_agents(pool)}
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
    mode = {b"0": False, b"1": True, b"2": "agents"}[sys.stdin.buffer.read(2)]
    print(json.dumps(asyncio.run(inspect_service(config, mode))))
