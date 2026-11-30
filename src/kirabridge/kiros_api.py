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
"""

from __future__ import annotations

from kirabridge.agent_manager.acp import ACPClient
from kirabridge.agent_manager.openrouter import OpenRouterAdapter
from kirabridge.agent_manager.openrouter_credentials import (
    credential_status,
    keychain_credential,
    keychain_status,
    opencode_credential,
)
from kirabridge.completion_handoff import record_completion
from kirabridge.openrouter_models import (
    OPENROUTER_DEEPSEEK_MAX_PRICE,
    OPENROUTER_DEFAULT_MODEL,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_PAID_MODELS,
    OPENROUTER_TOOL_MODELS,
)

# Credential source for ``OpenRouterAdapter`` configs built in memory: set
# ``openrouter_credential_source = OPENROUTER_MEMORY_CREDENTIAL_SOURCE`` and
# ``openrouter_credential_provider`` to a zero-argument callable returning the key.
OPENROUTER_MEMORY_CREDENTIAL_SOURCE = "memory"

__all__ = [
    "ACPClient",
    "OPENROUTER_DEEPSEEK_MAX_PRICE",
    "OPENROUTER_DEFAULT_MODEL",
    "OPENROUTER_FREE_MODELS",
    "OPENROUTER_MEMORY_CREDENTIAL_SOURCE",
    "OPENROUTER_PAID_MODELS",
    "OPENROUTER_TOOL_MODELS",
    "OpenRouterAdapter",
    "credential_status",
    "keychain_credential",
    "keychain_status",
    "opencode_credential",
    "record_completion",
]
