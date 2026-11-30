"""Narrow, stable facade for the KirOS module (KirOS docs/SPEC.md, section 8, item 1).

Purpose: give KirOS a single import surface -- ``kirabridge.kiros_api`` -- for the
stable KiraBridge building blocks it consumes. This module contains no logic; it
re-exports the canonical implementations so behaviour stays defined in one place.

Stability contract: the names in ``__all__`` are the supported surface. Renaming,
removing, or re-typing any of them requires a change from the KirOS point of view
and must be caught by tests/test_kiros_api.py. Everything else in KiraBridge
remains internal and may change without notice.

Credential note: ``keychain_credential`` and ``opencode_credential`` return a
secret string that stays in memory for the caller only. Never log, print, or
persist any key value obtained through this facade. The ``memory`` credential
source is for programmatic callers; config files cannot select it.

Team channel note: ``load_bridge_config``, ``local_peer`` and ``MCPClientPool`` are
the same path ``kirabridge team`` uses to reach the local daemon's MCP tools. The
principal token is read by ``local_peer`` and stays inside the returned peer; never
print it. KirOS is the terminal chat only: agents, tools and approvals stay in
KiraBridge, so the facade exports no agent or worker building blocks.
"""

from __future__ import annotations

from kirabridge.agent_manager.openrouter import OpenRouterAdapter
from kirabridge.agent_manager.openrouter_credentials import (
    credential_status,
    keychain_credential,
    keychain_status,
    opencode_credential,
)
from kirabridge.bridge_core.config import load_config as load_bridge_config
from kirabridge.local_runtime import peer as local_peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.openrouter_models import (
    OPENROUTER_DEFAULT_MODEL,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_PAID_MODELS,
)

# Credential source for ``OpenRouterAdapter`` configs built in memory: set
# ``openrouter_credential_source = OPENROUTER_MEMORY_CREDENTIAL_SOURCE`` and
# ``openrouter_credential_provider`` to a zero-argument callable returning the key.
OPENROUTER_MEMORY_CREDENTIAL_SOURCE = "memory"

__all__ = [
    "MCPClientPool",
    "OPENROUTER_DEFAULT_MODEL",
    "OPENROUTER_FREE_MODELS",
    "OPENROUTER_MEMORY_CREDENTIAL_SOURCE",
    "OPENROUTER_PAID_MODELS",
    "OpenRouterAdapter",
    "credential_status",
    "keychain_credential",
    "keychain_status",
    "load_bridge_config",
    "local_peer",
    "opencode_credential",
]
