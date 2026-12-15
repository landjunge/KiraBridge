"""Read one registered 4AllPass window's public vault-state indicator."""

import asyncio
from pathlib import Path

from kirabridge import family_windows
from kirabridge.bridge_core.models import BridgeError

BUNDLE_ID = family_windows.PRODUCTS["4allpass"][1]
STATUS_ELEMENT = "fourallpass-vault-lock-status"
LABELS = {
    "4AllPass · Locked": "locked",
    "4AllPass · Gesperrt": "locked",
    "4AllPass · Vault open": "unlocked",
    "4AllPass · Tresor geöffnet": "unlocked",
}


def _registered_app():
    try:
        registry = family_windows.read_registry()
        app = registry["apps"]["4allpass"]
        path = Path(app["path"])
        if (
            registry.get("enabled") is True
            and app["bundle_id"] == BUNDLE_ID
            and path.is_absolute()
            and path.suffix == ".app"
            and family_windows._installed_bundle(path, BUNDLE_ID)
        ):
            return str(path)
    except (BridgeError, KeyError, OSError, TypeError, ValueError):
        pass
    return None


def _observed_status(tree):
    if not isinstance(tree, dict) or tree.get("complete") is not True:
        return "unknown"
    nodes = tree.get("nodes")
    if not isinstance(nodes, list):
        return "unknown"
    matches = []
    for node in nodes:
        if not isinstance(node, dict):
            return "unknown"
        identifier = node.get("identifier")
        if identifier not in ("", STATUS_ELEMENT):
            continue
        trusted_metadata = (
            node.get("role") in ("AXGroup", "AXStatus")
            and node.get("secure_value_redacted") is False
            and node.get("value_omitted") is True
        )
        states = {
            LABELS[label] for label in (node.get("title"), node.get("description"))
            if isinstance(label, str) and label in LABELS
        } if trusted_metadata else set()
        if len(states) > 1 or (not states and identifier == STATUS_ELEMENT):
            return "unknown"
        if states:
            matches.append(states.pop())
    return matches[0] if len(matches) == 1 else "unknown"


async def vault_status(bridge, principal, *, pid, expected_started_at):
    """Reuse automatic native read authorization and return only the fixed enum."""
    decision = bridge.security.authorize(principal, "accessibility.inspect_metadata")
    if decision["approval_required"]:
        raise BridgeError("approval_required", "Reading the lock indicator requires automatic metadata access")
    path = await asyncio.to_thread(_registered_app)
    if path is None:
        return {"vault_status": "unknown"}
    observed = await bridge.native_queries.execute(
        principal, "accessibility.inspect_metadata", {
            "pid": pid, "expected_started_at": expected_started_at,
            "max_depth": 16, "max_nodes": 512, "tree_budget_ms": 4000,
        }, max_bytes=300000,
    )
    result = observed.get("result") or {}
    app = result.get("application") or {}
    if (
        app.get("bundle_id") != BUNDLE_ID or app.get("app_path") != path
        or app.get("pid") != pid or app.get("started_at") != expected_started_at
        or await asyncio.to_thread(_registered_app) != path
    ):
        return {"vault_status": "unknown"}
    return {"vault_status": _observed_status(result.get("tree") or {})}
