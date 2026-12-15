"""Operate on the fixed public lock controls of the registered 4AllPass app."""

import asyncio
from pathlib import Path

from kirabridge import family_windows
from kirabridge.bridge_core.models import BridgeError, UncertainExecution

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


def _matching_app(result, path, pid, started_at):
    app = result.get("application") or {}
    return (
        app.get("bundle_id") == BUNDLE_ID and app.get("app_path") == path
        and app.get("pid") == pid and app.get("started_at") == started_at
    )


def _tree_arguments(pid, expected_started_at):
    return {
        "pid": pid, "expected_started_at": expected_started_at,
        "max_depth": 16, "max_nodes": 512, "tree_budget_ms": 4000,
    }


def _lock_button(tree):
    names = {"4AllPass · Lock", "4AllPass · Sperren"}
    candidates = [
        node for node in tree["nodes"] if (
            node.get("identifier") in ("", "fourallpass-vault-lock-action")
            and node.get("role") == "AXButton"
            and node.get("value_omitted") is True
            and node.get("secure_value_redacted") is False
            and node.get("enabled") is True
            and "AXPress" in node.get("actions", ())
            and (node.get("title") in names or node.get("description") in names)
        )
    ]
    return candidates[0] if len(candidates) == 1 else None


async def vault_status(bridge, principal, *, pid, expected_started_at):
    """Reuse automatic native read authorization and return only the fixed enum."""
    decision = bridge.security.authorize(principal, "accessibility.inspect_metadata")
    if decision["approval_required"]:
        raise BridgeError("approval_required", "Reading the lock indicator requires automatic metadata access")
    path = await asyncio.to_thread(_registered_app)
    if path is None:
        return {"vault_status": "unknown"}
    observed = await bridge.native_queries.execute(
        principal, "accessibility.inspect_metadata",
        _tree_arguments(pid, expected_started_at), max_bytes=300000,
    )
    result = observed.get("result") or {}
    if not _matching_app(result, path, pid, expected_started_at) or (
        await asyncio.to_thread(_registered_app) != path
    ):
        return {"vault_status": "unknown"}
    return {"vault_status": _observed_status(result.get("tree") or {})}

async def lock_vault(bridge, principal, task_id, target, running):
    """Press one current, labelled Lock button and reconcile the same app once."""
    from kirabridge.platform_adapters.macos.control_models import AccessibilityMetadataPressInput

    inspect = "accessibility.inspect_metadata"
    press = "accessibility.press_metadata"
    bridge.security.authorize(principal, inspect)
    bridge.security.authorize(principal, press)
    pid, started_at = target.pid, target.expected_started_at

    async def read():
        return await bridge.system_modules.execute(
            inspect, _tree_arguments(pid, started_at), principal=principal, task_id=task_id,
        )

    async with bridge.desktop_input.transaction() as turn:
        path = await asyncio.to_thread(_registered_app)
        if path is None:
            raise BridgeError("fourallpass_target_unknown", "4AllPass is not registered")
        initial = await read()
        if not _matching_app(initial, path, pid, started_at):
            raise BridgeError("fourallpass_target_unknown", "The registered 4AllPass process changed")
        tree = initial.get("tree") or {}
        state = _observed_status(tree)
        if state == "locked":
            await running({"evidence_type": "fourallpass_already_locked", "effect_attempted": False})
            return {"vault_status": "locked", "action_attempts": 0}
        contracts = initial.get("control_contracts")
        if not isinstance(contracts, list) or "fourallpass_lock" not in contracts:
            raise BridgeError("fourallpass_lock_unavailable", "The native helper does not attest the lock guard")
        button = _lock_button(tree) if state == "unlocked" else None
        if button is None:
            raise BridgeError("fourallpass_lock_unavailable", "The exact 4AllPass Lock button is not verified")
        action = AccessibilityMetadataPressInput.model_validate({
            **target.model_dump(), "element_token": button.get("element_token"),
            "control_contract": "fourallpass_lock", "expected_app_path": path,
            "helper_pid": initial.get("helper_pid"), "worker_generation": initial.get("worker_generation"),
            "expected_revision": button.get("revision"),
        })
        def revalidate():
            bridge.security.authorize(principal, "fourallpass.vault.lock")
            if _registered_app() != path:
                raise BridgeError("fourallpass_target_unknown", "The 4AllPass registration changed")

        revalidate()
        await running({"evidence_type": "fourallpass_lock", "automatic_retry": False})
        turn.mark_attempted()
        accepted = await bridge.system_modules.execute(
            press, action.model_dump(), principal=principal, task_id=task_id, revalidate=revalidate,
        )
        if accepted.get("effect") != "accepted" or accepted.get("action_attempts") != 1:
            raise UncertainExecution("fourallpass_lock_unknown", "4AllPass Lock receipt is incomplete")
        try:
            current = await read()
            locked = (
                _matching_app(current, path, pid, started_at)
                and _observed_status(current.get("tree") or {}) == "locked"
                and await asyncio.to_thread(_registered_app) == path
            )
        except BridgeError:
            locked = False
        if not locked:
            raise UncertainExecution("fourallpass_lock_unknown", "4AllPass did not confirm the lock")
        return {"vault_status": "locked", "action_attempts": 1}
