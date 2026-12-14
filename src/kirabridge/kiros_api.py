"""Narrow, stable facade for the KirOS terminal chat.

KirOS sends every chat turn to a KiraBridge agent through the local daemon's MCP
tools and reads the team channel the same way. It needs exactly the path
``kirabridge team`` uses: ``load_bridge_config`` -> ``local_peer`` -> ``MCPClientPool``.
Agents, keys, models, tools, approvals and the TollGate budget check stay in
KiraBridge; the facade exports no provider, credential or agent building blocks.

Stability contract: the names in ``__all__`` are the supported surface and are
caught by tests/test_kiros_api.py. The principal token is read by ``local_peer``
and stays inside the returned peer; never print it. ``codex_verified_answer`` is
KiraBridge's proof of a finished Codex app-server turn, reused by KirOS's own
Codex session host instead of a second implementation.
"""

from __future__ import annotations

from kirabridge.bridge_core.config import Config
from kirabridge.bridge_core.config import load_config as load_bridge_config
from kirabridge.local_runtime import peer as local_peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.platform_adapters.codex_host import _verified_answer as codex_verified_answer
from kirabridge.roles import profiles

__all__ = [
    "MCPClientPool",
    "claim_team_turn",
    "codex_verified_answer",
    "load_bridge_config",
    "local_peer",
    "team_role_profiles",
]


def team_role_profiles(config: Config | None = None, *, product: str | None = None) -> list[dict]:
    """Describe roles for team composition without assigning a role or granting tools."""
    return profiles(config.roles if config is not None else None, product=product)


async def claim_team_turn(pool: MCPClientPool, **binding) -> dict:
    """Consume one direct grant on the existing authenticated connection, without retry."""
    from kirabridge.bridge_core.models import BridgeError
    from kirabridge.team_manager.models import TeamTurnClaim

    request = TeamTurnClaim.model_validate(binding).model_dump()
    response = await pool.call("daemon", "team_turn_claim", {"request": request})
    proof = response.structuredContent
    if response.isError or proof != {**binding, "state": "newly_claimed"}:
        raise BridgeError("team_claim_unconfirmed", "No fresh KirOS handoff confirmed")
    return proof
