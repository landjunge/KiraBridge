"""Operate on the fixed public lock controls of the registered 4AllPass app."""

import asyncio
from pathlib import Path

from kirabridge import family_windows
from kirabridge.bridge_core.models import BridgeError, UncertainExecution

BUNDLE_ID = family_windows.PRODUCTS["4allpass"][1]
STATUS_ELEMENT = "fourallpass-vault-lock-status"
# The desktop allows its private core 45 seconds before it creates the main window.
_WINDOW_READ_DELAYS = (0, 0.1, 0.25, 0.5, 1, 2, 4, 8, 8, 8, 8, 8)
_WINDOW_CONFIRMATION_SECONDS = 50
LABELS = {
    "4AllPass · Locked": "locked",
    "4AllPass · Gesperrt": "locked",
    "4AllPass · Vault open": "unlocked",
    "4AllPass · Tresor geöffnet": "unlocked",
}


SECTIONS = {
    "entries": ("Vault", "Tresor"),
    "browser": ("Browser", "Browser"),
    "access": ("Access", "Zugriff"),
    "settings": ("Settings", "Einstellungen"),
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
        if identifier != STATUS_ELEMENT:
            continue
        trusted_metadata = (
            node.get("role") in ("AXGroup", "AXStatus")
            and node.get("secure_value_redacted") is False
            and node.get("value_omitted") is True
        )
        states = (
            {
                LABELS[label]
                for label in (node.get("title"), node.get("description"))
                if isinstance(label, str) and label in LABELS
            }
            if trusted_metadata
            else set()
        )
        if len(states) > 1 or (not states and identifier == STATUS_ELEMENT):
            return "unknown"
        if states:
            matches.append(states.pop())
    return matches[0] if len(matches) == 1 else "unknown"


def _matching_app(result, path, pid, started_at):
    app = result.get("application") or {}
    return (
        app.get("bundle_id") == BUNDLE_ID
        and app.get("app_path") == path
        and app.get("pid") == pid
        and app.get("started_at") == started_at
    )


def _tree_arguments(pid, expected_started_at):
    return {
        "pid": pid,
        "expected_started_at": expected_started_at,
        "max_depth": 16,
        "max_nodes": 512,
        "tree_budget_ms": 4000,
        "control_scope": "fourallpass",
    }


def _observed_section(tree):
    if tree.get("complete") is not True:
        return "unknown"
    regions = []
    for node in tree["nodes"]:
        if (
            node.get("role") not in {"AXGroup", "AXLandmarkRegion"}
            or node.get("identifier") != "fourallpass-active-section"
            or node.get("value_omitted") is not True
            or node.get("secure_value_redacted") is not False
        ):
            continue
        labels = (node.get("title"), node.get("description"))
        matches = [
            section
            for section, (en, de) in SECTIONS.items()
            if "4AllPass · Active section · " + en in labels
            or "4AllPass · Aktiver Bereich · " + de in labels
        ]
        if len(matches) > 1 or (
            not matches and node.get("identifier") == "fourallpass-active-section"
        ):
            return "unknown"
        regions.extend(matches)
    return regions[0] if len(regions) == 1 else "unknown"


def _control_button(tree, identifier, names):
    candidates = [
        node
        for node in tree["nodes"]
        if (
            node.get("identifier") == identifier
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
        raise BridgeError(
            "approval_required", "Reading the lock indicator requires automatic metadata access"
        )
    path = await asyncio.to_thread(_registered_app)
    if path is None:
        return {"vault_status": "unknown"}
    observed = await bridge.native_queries.execute(
        principal,
        "accessibility.inspect_metadata",
        _tree_arguments(pid, expected_started_at),
        max_bytes=300000,
    )
    result = observed.get("result") or {}
    if (
        result.get("control_scope") != "fourallpass"
        or not _matching_app(result, path, pid, expected_started_at)
        or (await asyncio.to_thread(_registered_app) != path)
    ):
        return {"vault_status": "unknown"}
    return {"vault_status": _observed_status(result.get("tree") or {})}


async def operate_vault(bridge, principal, task_id, operation, target, running):
    """Press one named control and verify the corresponding public state."""
    section = getattr(target, "section", None)
    if section is None:
        contract, identifier = "fourallpass_lock", "fourallpass-vault-lock-action"
        names = ("4AllPass · Lock", "4AllPass · Sperren")
        state_field, desired, observe = "vault_status", "locked", _observed_status
        error_prefix = "fourallpass_lock"
    else:
        contract, identifier = "fourallpass_section", f"fourallpass-section-{section}"
        names = tuple("4AllPass · " + label for label in SECTIONS[section])
        state_field, desired, observe = "section", section, _observed_section
        error_prefix = "fourallpass_section"
    from kirabridge.platform_adapters.macos.control_models import AccessibilityMetadataPressInput

    inspect = "accessibility.inspect_metadata"
    press = "accessibility.press_metadata"
    bridge.security.authorize(principal, inspect)
    bridge.security.authorize(principal, press)
    pid, started_at = target.pid, target.expected_started_at

    async def read():
        return await bridge.system_modules.execute(
            inspect,
            _tree_arguments(pid, started_at),
            principal=principal,
            task_id=task_id,
        )

    async with bridge.desktop_input.transaction() as turn:
        path = await asyncio.to_thread(_registered_app)
        if path is None:
            raise BridgeError("fourallpass_target_unknown", "4AllPass is not registered")
        initial = await read()
        if not _matching_app(initial, path, pid, started_at):
            raise BridgeError(
                "fourallpass_target_unknown", "The registered 4AllPass process changed"
            )
        if initial.get("control_scope") != "fourallpass":
            raise BridgeError(
                error_prefix + "_unavailable", "The native helper did not verify the control scope"
            )
        tree = initial.get("tree") or {}
        unlocked = _observed_status(tree) == "unlocked"
        current = observe(tree) if section is None or unlocked else "unknown"
        if current == desired:
            await running(
                {"evidence_type": "fourallpass_already_in_state", "effect_attempted": False}
            )
            return {state_field: desired, "action_attempts": 0}
        contracts = initial.get("control_contracts")
        if not isinstance(contracts, list) or contract not in contracts:
            raise BridgeError(
                error_prefix + "_unavailable", "The native helper does not attest the control guard"
            )
        can_observe_control = unlocked and (section is None or current != "unknown")
        button = _control_button(tree, identifier, names) if can_observe_control else None
        if button is None:
            raise BridgeError(
                error_prefix + "_unavailable", "The exact 4AllPass control is not verified"
            )
        action = AccessibilityMetadataPressInput.model_validate(
            {
                **target.model_dump(exclude={"section"}),
                "element_token": button.get("element_token"),
                "control_contract": contract,
                "expected_app_path": path,
                "expected_section": section,
                "helper_pid": initial.get("helper_pid"),
                "worker_generation": initial.get("worker_generation"),
                "expected_revision": button.get("revision"),
            }
        )

        def revalidate():
            bridge.security.authorize(principal, operation)
            if _registered_app() != path:
                raise BridgeError("fourallpass_target_unknown", "The 4AllPass registration changed")

        revalidate()
        await running({"evidence_type": error_prefix, "automatic_retry": False})
        turn.mark_attempted()
        accepted = await bridge.system_modules.execute(
            press,
            action.model_dump(exclude_none=True),
            principal=principal,
            task_id=task_id,
            revalidate=revalidate,
        )
        if accepted.get("effect") != "accepted" or accepted.get("action_attempts") != 1:
            raise UncertainExecution(
                error_prefix + "_unknown", "4AllPass control receipt is incomplete"
            )
        try:
            current = await read()
            current_tree = current.get("tree") or {}
            confirmed = (
                current.get("control_scope") == "fourallpass"
                and _matching_app(current, path, pid, started_at)
                and (section is None or _observed_status(current_tree) == "unlocked")
                and observe(current_tree) == desired
                and await asyncio.to_thread(_registered_app) == path
            )
        except BridgeError:
            confirmed = False
        if not confirmed:
            raise UncertainExecution(
                error_prefix + "_unknown", "4AllPass did not confirm the requested state"
            )
        return {state_field: desired, "action_attempts": 1}


async def show_app(bridge, principal, task_id, scope, running):
    """Open the registered bundle once and confirm an on-screen app window."""
    launch = "apps.launch"
    windows = "windows.list"
    bridge.security.authorize(principal, launch)
    bridge.security.authorize(principal, windows)

    async with bridge.desktop_input.transaction() as turn:
        path = await asyncio.to_thread(_registered_app)
        if path is None:
            raise BridgeError("fourallpass_target_unknown", "4AllPass is not registered")

        def revalidate():
            for operation in ("fourallpass.show", launch, windows):
                bridge.security.authorize(principal, operation)
            if _registered_app() != path:
                raise BridgeError("fourallpass_target_unknown", "The 4AllPass registration changed")
            with scope.directory(path):
                pass

        revalidate()
        await running({"evidence_type": "fourallpass_show", "automatic_retry": False})
        turn.mark_attempted()
        receipt = await bridge.system_modules.execute(
            launch,
            {"app_path": path},
            principal=principal,
            task_id=task_id,
            revalidate=revalidate,
        )
        app = receipt.get("application") or {}
        pid, started_at = app.get("pid"), app.get("started_at")
        if (
            receipt.get("effect") != "accepted"
            or type(pid) is not int
            or pid <= 0
            or type(started_at) not in (int, float)
            or not 0 < started_at < float("inf")
            or not _matching_app(receipt, path, pid, started_at)
        ):
            raise UncertainExecution(
                "fourallpass_show_unknown", "4AllPass launch identity was not confirmed"
            )

    generation = f"{started_at:.6f}"
    # NSWorkspace can return before the app has published its first window.
    arguments = {"owner_pid": pid, "expected_start": generation, "include_titles": False}
    try:
        async with asyncio.timeout(_WINDOW_CONFIRMATION_SECONDS):
            for delay in _WINDOW_READ_DELAYS:
                if delay:
                    await asyncio.sleep(delay)
                try:
                    bridge.security.authorize(principal, windows)
                    if await asyncio.to_thread(_registered_app) != path:
                        break
                    current = await bridge.system_modules.execute(
                        windows,
                        arguments,
                        principal=principal,
                        task_id=task_id,
                    )
                except BridgeError:
                    break
                if (
                    any(
                        row.get("owner_pid") == pid
                        and row.get("application_start") == generation
                        and type(row.get("layer")) is int
                        and row["layer"] == 0
                        and row.get("on_screen") is True
                        for row in current.get("windows", ())
                    )
                    and await asyncio.to_thread(_registered_app) == path
                ):
                    return {"window_status": "visible", "action_attempts": 1}
    except TimeoutError:
        pass
    raise UncertainExecution(
        "fourallpass_show_unknown", "An on-screen 4AllPass window was not confirmed"
    )
