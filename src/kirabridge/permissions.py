"""The three operator permission levels, shared by every authenticated entry point."""

from __future__ import annotations

from kirabridge.bridge_core.config import PrincipalConfig
from kirabridge.bridge_core.models import digest
from kirabridge.operations import READ_OPERATIONS, capability_for

LEVELS = {"full": "Voll erlaubt", "medium": "Mittel", "ask": "Nur mit Erlaubnis"}


def level_for(policy: PrincipalConfig) -> str:
    if policy.permission_level:
        return policy.permission_level
    if policy.approval_mode == "manual":
        return "ask"
    return "full" if policy.allow_any_executable and "/" in policy.roots else "medium"


def direct_terminal_required(config, principal):
    policy = config.principals.get(principal)
    return principal == "chatgpt" or bool(policy and policy.client_type == "chatgpt")


def visible_execution(config, principal, operation, *, background=False):
    """ChatGPT commands stay visible unless the caller explicitly asks for a background process."""
    if operation == "terminal.execute" and background:
        return False
    return operation == "terminal.visible" or (
        operation == "terminal.execute" and direct_terminal_required(config, principal)
    )


def automatic_for(policy: PrincipalConfig, operation: str) -> bool:
    if operation in policy.automatic_operations:
        return True
    # Existing policies retain their exact behavior until the operator selects a level.
    if policy.permission_level is None:
        return policy.approval_mode == "automatic"
    return policy.permission_level == "full" or (
        policy.permission_level == "medium" and operation in READ_OPERATIONS
    )


def messaging_automatic(policy: PrincipalConfig) -> bool:
    """Messaging has its own legacy gate. Peers and capabilities are checked separately."""
    return policy.permission_level is not None or policy.approval_mode == "automatic"


def default_approval_mode(policy: PrincipalConfig) -> str:
    """Default execution only. Each request still needs its own decision."""
    return "automatic" if automatic_for(policy, "terminal.execute") else "manual"


def permission_overview(policy: PrincipalConfig) -> dict[str, str]:
    level = level_for(policy)
    return {
        "approval_mode": default_approval_mode(policy),
        "permission_level": level,
        "permission_label": LEVELS[level],
    }


_REVISION_FIELDS = (
    "capabilities",
    "client_type",
    "permission_level",
    "approval_mode",
    "automatic_operations",
    "roots",
    "read_roots",
    "executables",
    "allow_any_executable",
    "terminal_roots",
    "agents",
    "message_peers",
    "team_only_execution",
)
# One entry per process: the revision is a pure function of the whitelist fields.
# The frozen fingerprint detects in-place policy edits without re-serializing and
# hashing the whole whitelist on every authorization decision.
_revision_cache: tuple[object, tuple, str] | None = None


def _revision_fingerprint(config):
    def frozen(value):
        return tuple(value) if isinstance(value, list) else value

    gate = config.session_input_policy
    return (
        tuple(
            (name, tuple(frozen(getattr(policy, field)) for field in _REVISION_FIELDS))
            for name, policy in config.principals.items()
        ),
        gate.enabled,
        tuple(gate.principals),
        gate.timeout_seconds,
    )


def permission_revision(config):
    """Explicit authorization whitelist; never serialize credentials in status paths."""
    global _revision_cache
    fingerprint = _revision_fingerprint(config)
    cached = _revision_cache
    if cached is not None and cached[0] is config and cached[1] == fingerprint:
        return cached[2]
    fields = _REVISION_FIELDS
    revision = digest(
        {
            "principals": {
                name: {field: getattr(policy, field) for field in fields}
                for name, policy in config.principals.items()
            },
            "session_input_policy": {
                "enabled": config.session_input_policy.enabled,
                "principals": config.session_input_policy.principals,
                "timeout_seconds": config.session_input_policy.timeout_seconds,
            },
        }
    )
    _revision_cache = (config, fingerprint, revision)
    return revision


def decision(config, principal, operation, *, text=None):
    """One effective policy decision; never substitutes an exception for a capability.

    No filesystem reads: the revision identifies the configuration actually used
    by this process. A missing text reports whether an input would need buffering.
    Exact-task approvals and persisted historical buffers remain separate evidence.
    """
    policy = config.principals.get(principal)
    required = {capability_for(operation)}
    if operation in {
        "windows.keyboard.sequence",
        "windows.keyboard.shortcut",
        "windows.keyboard.text",
    }:
        required.add("windows.keyboard.inspect")
    if operation == "windows.window.control":
        required.add("windows.window.list")
    if operation in {"windows.app.launch", "windows.app.focus"}:
        required.add("windows.app.list")
    if operation == "windows.app.focus":
        required.add("windows.window.control")
    if operation == "windows.console.handoff":
        required.add("windows.console.status")
    if operation in {"keyboard.control", "keyboard.sequence"}:
        required.update({"keyboard.inspect", "apps.list", "app.focus"})
    if operation == "keyboard.action":
        required.add("keyboard.profiles.read")
    if operation in {"session.input", "terminal.visible"} or (
        operation in {"terminal.execute", "admin.execute"}
        and direct_terminal_required(config, principal)
    ):
        required.update({"session.inspect", "session.input", "terminal.execute"})
    if operation == "session.open":
        required.add("terminal.execute")
    missing = sorted(required - set(policy.capabilities if policy else []))
    exception = bool(policy and operation in policy.automatic_operations)
    gate = config.session_input_policy
    buffered = bool(
        policy
        and operation == "session.input"
        and gate.enabled
        and principal in gate.principals
        and not exception
    )
    # This is the optional terminal buffer, not the retired Kira/Eve voice gate.
    from kirabridge.session_input_policy import marked

    held = buffered and (text is None or not marked(text))
    automatic = bool(policy and not missing and automatic_for(policy, operation) and not held)
    reason = (
        "missing_capability"
        if missing
        else "terminal_confirmation_buffer"
        if held
        else "standing_operation_grant"
        if exception
        else "level_automatic"
        if automatic
        else "user_approval_required"
    )
    return {
        "principal": principal,
        "operation": operation,
        "authorized": not missing,
        "automatic": automatic,
        "approval_required": not missing and not automatic,
        "reason": reason,
        "missing_capabilities": missing,
        "standing_exception": exception,
        "buffer_enabled": buffered,
        "buffer_required": held,
        "permission_level": level_for(policy) if policy else None,
        "config_revision": config._effective_sha256,
        "permission_revision": permission_revision(config),
        "config_file_sha256": config._source_sha256,
    }


def permission_summary(config, principal):
    policy = config.principals[principal]
    exceptions = [decision(config, principal, op) for op in policy.automatic_operations]
    label = LEVELS[level_for(policy)]
    if exceptions:
        label += " · dauerhafte Ausnahme: Terminaleingabe"
    return {
        "label": label,
        "exceptions": exceptions,
        "config_revision": config._effective_sha256,
        "permission_revision": permission_revision(config),
    }


def state_exclusions(config, policy):
    explicit_full_grant = (
        policy.permission_level is not None and policy.allow_any_executable and "/" in policy.roots
    )
    return [] if explicit_full_grant else [str(config.state_path)]
