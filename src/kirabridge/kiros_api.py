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

from kirabridge.bridge_core.config import load_config as load_bridge_config
from kirabridge.local_runtime import peer as local_peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.platform_adapters.codex_host import _verified_answer as codex_verified_answer

__all__ = ["MCPClientPool", "codex_verified_answer", "load_bridge_config", "local_peer"]
