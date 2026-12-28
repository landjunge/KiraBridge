"""Fixed native family switch, before Bridge/SQLite initialization.

The operator-owned registry freezes an existing automatic policy decision. It is
not a browser-provided capability, and cannot override or extend the live policy.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import plistlib
import stat
import sys
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from kirabridge import paths as central_paths
from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.permissions import decision, state_exclusions
from kirabridge.platform_adapters.macos.system_identity import installed_native_contract
from kirabridge.platform_adapters.macos.system_transport import NativeSystemTransport, _private_file

PRODUCTS = {
    "kirabridge": ("/Applications/KiraBridge.app", "de.netzwerkpunkt.kirabridge"),
    "threaddesk": ("/Applications/ThreadDesk.app", "de.netzwerkpunkt.threaddesk.tauri"),
    "4allpass": ("/Applications/4AllPass.app", "de.netzwerkpunkt.fourallpass"),
    "tollgate": ("/Applications/TollGate.app", "de.netzwerkpunkt.tollgate"),
    "agent-authority": ("/Applications/Agent Authority.app", "de.agentauthority.observer"),
    # Optional sixth product (owner decision 10.12.2026: KirOS is its own app). Registrations
    # without it stay valid; it is switchable only when it is registered.
    "kiros": ("/Applications/KirOS.app", "de.netzwerkpunkt.kiros"),
}
REQUIRED_PRODUCTS = ("kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority")
REQUIRED = ("windows.focus", "accessibility.set", "apps.launch")
SCHEMA = "kirabridge.family-windows.v1"


class FamilyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    target: Literal["kirabridge", "threaddesk", "4allpass", "tollgate", "agent-authority", "kiros"]
    source_pid: StrictInt = Field(gt=1, le=2147483647)
    source_start: str | None = Field(default=None, pattern=r"^[0-9]{1,12}\.[0-9]{6}$")


def registry_path() -> Path:
    return central_paths.family_windows_file()


def read_registry() -> dict:
    try:
        raw, info = _private_file(registry_path(), 65536)
    except FileNotFoundError:
        raise BridgeError("family_registry_missing", "Family windows are not registered") from None
    if info.st_mode & 0o077 or info.st_uid != os.getuid():
        raise BridgeError("family_registry_invalid", "Registration must be owner-only")
    value = json.loads(raw)
    if not isinstance(value, dict) or value.get("schema") != SCHEMA:
        raise BridgeError("family_registry_invalid", "Invalid operator family registration")
    return value


def policy_snapshot(config, principal: str) -> dict:
    if principal != "local" or not config._source_path or not config._source_sha256:
        raise BridgeError("family_policy_required", "An existing local policy file is required")
    for operation in REQUIRED:
        result = decision(config, principal, operation)
        if not result["authorized"] or not result["automatic"]:
            raise BridgeError(
                "family_policy_denied", "Existing automatic native grants are required"
            )
    # Validate file ownership/mode as well as the loader's policy bytes.
    raw, _ = _private_file(Path(config._source_path), 2 * 1024 * 1024)
    if hashlib.sha256(raw).hexdigest() != config._source_sha256:
        raise BridgeError("family_policy_changed", "Policy changed during admission")
    return {
        "path": config._source_path,
        "sha256": config._source_sha256,
        "principal": principal,
        "operations": list(REQUIRED),
    }


def _installed_bundle(path: Path, bundle_id: str) -> bool:
    try:
        raw, _ = _private_file(path / "Contents/Info.plist", 65536)
        info = plistlib.loads(raw)
        name = info.get("CFBundleExecutable") if isinstance(info, dict) else None
        if (
            not isinstance(name, str)
            or info.get("CFBundleIdentifier") != bundle_id
            or name in {"", ".", ".."}
            or "/" in name
        ):
            return False
        executable = path / "Contents/MacOS" / name
        file_info = executable.lstat()
        return (
            path.resolve(strict=True) == path
            and executable.resolve(strict=True) == executable
            and stat.S_ISREG(file_info.st_mode)
            and file_info.st_uid in {0, os.getuid()}
            and not file_info.st_mode & 0o022
            and os.access(executable, os.X_OK)
        )
    except (OSError, ValueError):
        return False


def _registration_apps(overrides: list[str]) -> dict:
    selected = {}
    for override in overrides:
        product, mark, value = override.partition("=")
        if not mark or product not in PRODUCTS or product in selected:
            raise BridgeError(
                "family_registration_override_invalid", "Use one --app PRODUCT=PATH per catalog ID"
            )
        path = Path(value)
        if (
            not path.is_absolute()
            or path.suffix != ".app"
            or not _installed_bundle(path, PRODUCTS[product][1])
        ):
            raise BridgeError(
                "family_registration_override_invalid",
                f"{product} needs an exact installed application bundle",
            )
        selected[product] = path

    for product, (default, bundle_id) in PRODUCTS.items():
        if product in selected:
            continue
        default = Path(default)
        installed = _installed_bundle(default, bundle_id)
        if product not in REQUIRED_PRODUCTS and not installed:
            continue  # optional product that is not installed stays unregistered
        # Always emit the canonical location, or a disabled placeholder there.
        # Noncanonical owner-selected bundles are explicit overrides only.
        selected[product] = default

    return {
        product: {"path": str(selected[product]), "bundle_id": bundle_id}
        for product, (_, bundle_id) in PRODUCTS.items()
        if product in selected
    }


def registration_template(config, principal: str, overrides: list[str] | None = None) -> dict:
    return {
        "schema": SCHEMA,
        "enabled": False,
        "policy": policy_snapshot(config, principal),
        "apps": _registration_apps(overrides or []),
    }


def validate_registry(value, expected_policy):
    if (
        set(value) != {"schema", "enabled", "policy", "apps"}
        or value.get("schema") != SCHEMA
        or value.get("enabled") is not True
        or value.get("policy") != expected_policy
        or not isinstance(value.get("apps"), dict)
        or not set(REQUIRED_PRODUCTS) <= set(value["apps"]) <= set(PRODUCTS)
    ):
        raise BridgeError(
            "family_registry_invalid", "Registration does not match the current policy"
        )
    for key, item in value["apps"].items():
        if (
            not isinstance(item, dict)
            or set(item) != {"path", "bundle_id"}
            or item.get("bundle_id") != PRODUCTS[key][1]
            or not isinstance(item.get("path"), str)
            or not item["path"].startswith("/")
            or not item["path"].endswith(".app")
        ):
            raise BridgeError("family_registry_invalid", "Invalid fixed product registration")


def installer_registry_location(config_path: str) -> dict:
    """Bind the legacy directory alias only to the same private policy directory.

    The registry file itself must never be a link. Return the canonical write
    destination and the alias identity so a replacement invalidates the plan.
    """
    path = registry_path()
    folder = path.parent
    if not folder.is_symlink():
        if not path.is_absolute() or folder.resolve() != folder:
            raise BridgeError("family_registry_invalid", "Noncanonical registration directory")
        return {"path": str(path), "alias": None}

    policy = Path(config_path)
    link = folder.lstat()
    parent = folder.parent.lstat()
    if (
        path != Path.home() / ".config/kirabridge/family-windows.json"
        or folder.parent.resolve(strict=True) != folder.parent
        or parent.st_uid != os.getuid()
        or parent.st_mode & 0o022
        or link.st_uid != os.getuid()
        or not stat.S_ISLNK(link.st_mode)
        or not policy.is_absolute()
        or policy.resolve(strict=True) != policy
        or folder.parent / folder.readlink() != policy.parent
    ):
        raise BridgeError("family_registry_invalid", "Unverified registration directory alias")
    directory = policy.parent.lstat()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.getuid()
        or (directory.st_mode & 0o077)
    ):
        raise BridgeError("family_registry_invalid", "Registration directory must be private")
    return {
        "path": str(policy.parent / path.name),
        "alias": [link.st_dev, link.st_ino, link.st_ctime_ns, directory.st_dev, directory.st_ino],
    }


def installer_registry_snapshot(config_path: str) -> dict | None:
    """Read-only proof for the installer, never a registration/grant creator.

    Only an already enabled, exact, fully valid owner registry may be rebound
    by a proven installer-owned, policy-neutral config edit. The caller must
    preserve the registry bytes and recheck this hash before replacing them.
    A previously stale registry cannot establish this proof.
    """
    location = installer_registry_location(config_path)
    path = Path(location["path"])
    try:
        raw, info = _private_file(path, 65536)
    except FileNotFoundError:
        return None
    if (
        path.resolve(strict=True) != path
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o600
    ):
        raise BridgeError("family_registry_invalid", "Registration must be owner-only")
    config = load_config(config_path)
    snapshot = policy_snapshot(config, "local")
    _, policy_info = _private_file(Path(snapshot["path"]), 2 * 1024 * 1024)
    if policy_info.st_uid != os.getuid() or policy_info.st_mode & 0o077:
        raise BridgeError("family_policy_required", "Owner-only policy is required for rebinding")

    def unique_pairs(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Duplicate registration field")
            value[key] = item
        return value

    registry = json.loads(raw, object_pairs_hook=unique_pairs)
    validate_registry(registry, snapshot)
    paths = [entry["path"] for entry in registry["apps"].values()]
    if len(set(paths)) != len(paths):
        raise BridgeError("family_registry_invalid", "Registered paths must be distinct")
    digest = hashlib.sha256(raw).hexdigest()
    for target, entry in registry["apps"].items():
        if not _installed_bundle(Path(entry["path"]), entry["bundle_id"]):
            raise BridgeError(
                "family_registry_invalid", "Registered bundle is not exactly installed"
            )
        proof = authorize_registered_path(config, "local", registry, target)
        if proof["registry_sha256"] != digest or proof["policy_sha256"] != snapshot["sha256"]:
            raise BridgeError("family_policy_changed", "Registration changed during snapshot")
    current = load_config(config_path)
    current_raw, current_info = _private_file(path, 65536)
    if (
        installer_registry_location(config_path) != location
        or current_raw != raw
        or (current_info.st_dev, current_info.st_ino) != (info.st_dev, info.st_ino)
        or stat.S_IMODE(current_info.st_mode) != 0o600
        or current_info.st_uid != os.getuid()
        or policy_snapshot(current, "local") != snapshot
    ):
        raise BridgeError("family_policy_changed", "Registration changed during snapshot")
    return {**location, "sha256": digest, "policy_sha256": snapshot["sha256"]}


def authorize_registered_path(config, principal: str, registry: dict, target: str) -> dict:
    """Exactly Bridge.apps.launch's directory gate, including state exclusions.

    The native host repeats this through the installed CLI at the effect boundary;
    a registration/capability/permission level never substitutes for a root grant.
    """
    policy = config.principals[principal]
    path = registry["apps"][target]["path"]
    scope = PathScope(policy.roots, excluded=state_exclusions(config, policy))
    with scope.directory(path) as descriptor:
        directory = os.fstat(descriptor)
    raw, _ = _private_file(registry_path(), 65536)
    if json.loads(raw) != registry:
        raise BridgeError("family_policy_changed", "Registration changed during scope check")
    return {
        "success": True,
        "target": target,
        "app_path": path,
        "policy_sha256": config._source_sha256,
        "registry_sha256": hashlib.sha256(raw).hexdigest(),
        "directory_device": str(directory.st_dev),
        "directory_inode": str(directory.st_ino),
    }


def validate_receipt(value, target):
    if not isinstance(value, dict):
        raise UncertainExecution("family_receipt_unknown", "Native effect receipt is incomplete")
    bounds = value.get("actual_outer_bounds", {})
    if (
        value.get("success") is not True
        or "error" in value
        or value.get("execution_outcome_unknown") is True
        or value.get("active_product") != target
        or type(value.get("visible_family_windows")) is not int
        or value["visible_family_windows"] != 1
        or not isinstance(bounds, dict)
        or any(
            type(bounds.get(k)) not in (int, float) or not math.isfinite(bounds[k])
            for k in ("x", "y", "width", "height")
        )
        or bounds["width"] <= 0
        or bounds["height"] <= 0
    ):
        raise UncertainExecution("family_receipt_unknown", "Native effect receipt is incomplete")
    return value


async def execute_family(args, *, transport=None):
    """Only a pinned installed native app is a production backend; never swift/shell."""
    if args.action not in {"registration", "path-check"} and sys.platform != "darwin":
        raise BridgeError("family_unsupported", "Native family windows require macOS")
    config = load_config(args.config)
    snapshot = policy_snapshot(config, args.principal)
    if args.action == "registration":
        return registration_template(config, args.principal, getattr(args, "app", None))
    admitted_registry = read_registry()
    validate_registry(admitted_registry, snapshot)
    if args.action == "path-check":
        if args.target not in PRODUCTS or args.target not in admitted_registry["apps"]:
            raise BridgeError("family_target_invalid", "Unknown or unregistered family product")
        return authorize_registered_path(config, args.principal, admitted_registry, args.target)
    try:
        source_pid = int(args.source_pid)
    except (TypeError, ValueError):
        raise BridgeError(
            "family_source_invalid", "An exact native source PID is required"
        ) from None
    request = FamilyRequest(
        target=args.target, source_pid=source_pid, source_start=args.source_start
    )
    if args.action == "switch":
        if request.target not in admitted_registry["apps"]:
            raise BridgeError("family_target_invalid", "Family product is not registered")
        authorize_registered_path(config, args.principal, admitted_registry, request.target)
    if transport is None:
        contract = installed_native_contract(__file__)
        if not contract.get("expected_commit"):
            raise BridgeError(
                "family_installed_backend_required", "A pinned installed native release is required"
            )
        transport = NativeSystemTransport(**contract, timeout=30)
        metadata = transport.snapshot_metadata()
        if not metadata.get("available"):
            raise BridgeError(
                "family_backend_unavailable", "Pinned native family backend unavailable"
            )
        raw, _ = _private_file(Path(metadata["executable"]).parent.parent / "Info.plist", 65536)
        protocol = plistlib.loads(raw).get("KiraBridgeFamilyWindowProtocol")
        if type(protocol) is not int or protocol != 1:
            raise BridgeError(
                "family_backend_unavailable", "Installed app lacks the native family protocol"
            )

    def revalidate():
        current = load_config(args.config)
        if (
            policy_snapshot(current, args.principal) != snapshot
            or read_registry() != admitted_registry
        ):
            raise BridgeError(
                "family_policy_changed", "Registration/policy changed before dispatch"
            )
        if args.action == "switch":
            authorize_registered_path(current, args.principal, admitted_registry, request.target)

    try:
        value = await transport.request(
            "family.window." + args.action,
            request.model_dump(exclude_none=True),
            principal=args.principal,
            before_send=revalidate,
        )
        return validate_receipt(value, request.target) if args.action == "switch" else value
    finally:
        await transport.close()


def failure(exc, *, mutating=True):
    unknown = mutating and isinstance(exc, UncertainExecution)
    code = getattr(exc, "code", "family_invalid_request")
    operator_codes = {
        "family_registry_missing",
        "family_registration_override_invalid",
        "family_registration_ambiguous",
    }
    message = "Family window operation failed; inspect before retrying"
    if code in operator_codes:
        message = str(exc)
    return {
        "success": False,
        "error": {
            "code": code,
            "message": message,
        },
        "execution_outcome_unknown": unknown,
    }
