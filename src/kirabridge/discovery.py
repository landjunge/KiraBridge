"""One principal-scoped truth about grants, execution routes and fresh observations."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import get_args

from kirabridge import __version__
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.permissions import decision, direct_terminal_required, permission_revision
from kirabridge.platform_adapters import current_platform


def _snapshot_facts(bridge, principal, *, passive=False):
    policy = bridge.security.principal(principal)
    observed = getattr(bridge, "discovery_observations", {}).get(principal)
    current_permissions = permission_revision(bridge.config)
    platform = bridge.macos.passive_snapshot() if passive else bridge.macos.snapshot()
    access = decision(bridge.config, principal, "session.catalog")
    if observed and observed.get("permission_revision") != current_permissions:
        observed = None
    if not access["authorized"] or access["approval_required"]:
        observed = {
            "status": "not_authorized" if not access["authorized"] else "approval_required",
            "sessions": [],
            "permission_revision": current_permissions,
        }
    revision = digest(
        {
            "version": __version__,
            "instance": bridge.runtime["instance_id"],
            "permissions": current_permissions,
            "platform": platform["revision"],
            "agents": {
                name: value.model_dump(mode="json")
                for name, value in bridge.config.agents.items()
                if name in policy.agents
            },
            "sessions": observed.get("revision") if observed else None,
        }
    )
    return policy, observed, current_permissions, platform, revision


def epoch(bridge, principal):
    """Fresh lightweight schema epoch, without the full presentation payload."""
    _, _, permissions, platform, revision = _snapshot_facts(bridge, principal, passive=True)
    return {
        "version": __version__,
        "instance_id": bridge.runtime["instance_id"],
        "principal": principal,
        "revision": revision,
        "permission_revision": permissions,
        "platform_revision": platform["revision"],
    }


def route_limits(name, desktop_timeout):
    """Keep single reads, shared batches and execution phases distinct."""
    from kirabridge.desktop_input import DESKTOP_EFFECT_OPERATIONS
    from kirabridge.native_queries import NATIVE_READ_OPERATIONS, NATIVE_READ_SECONDS
    from kirabridge.read_queries import BATCH_BYTE_LIMIT, BATCH_PAGE_LIMIT, READ_BATCH_SECONDS
    from kirabridge.read_query import DIRECT_MAX_BYTES, NATIVE_MAX_BYTES, ReadQuery

    info = {}
    if (
        name in {"file.read", "session.read", "process.output", "file.list", "session.catalog"}
        or name in NATIVE_READ_OPERATIONS
    ):
        limits = {"batch_shared_seconds": READ_BATCH_SECONDS}
        if name == "file.list":
            limits.update(
                default_limit=ReadQuery.model_fields["limit"].default,
                batch_max_limit=BATCH_PAGE_LIMIT,
            )
        elif name != "session.catalog":
            limits.update(
                default_max_bytes=ReadQuery.model_fields["max_bytes"].default,
                max_bytes=NATIVE_MAX_BYTES if name in NATIVE_READ_OPERATIONS else DIRECT_MAX_BYTES,
                batch_shared_bytes=BATCH_BYTE_LIMIT,
            )
        if name in NATIVE_READ_OPERATIONS:
            limits["single_seconds"] = NATIVE_READ_SECONDS
        info["read_query_limits"] = limits
    if name in DESKTOP_EFFECT_OPERATIONS:
        info["phase_seconds"] = {"lock_wait": desktop_timeout, "desktop_turn": desktop_timeout}
    elif name in {"terminal.visible", "session.input"}:
        from kirabridge.task_manager.direct import NativeAdmission

        info["phase_seconds"] = {"native_admission": NativeAdmission.timeout}
    elif name == "appcard.run":
        from kirabridge.appcards.execute import TIMEOUT

        info["phase_seconds"] = {"card_execution": TIMEOUT}
    return info


def operation_overview(rows):
    """Project current permitted operation rows without advertising runtime readiness."""
    from kirabridge.native_queries import NATIVE_READ_OPERATIONS
    from kirabridge.read_query import ReadQuery

    direct_reads = get_args(ReadQuery.model_fields["operation"].annotation)
    overview = {}
    for name, row in rows.items():
        permission = row["permission_decision"]
        if row.get("transport") == "read_query" or (
            permission["automatic"] and name in direct_reads
        ):
            route = {"tool": "read_query", "arguments": {"query": {"operation": name}}}
        elif permission["automatic"] and name in NATIVE_READ_OPERATIONS:
            route = {
                "tool": "read_query",
                "arguments": {
                    "query": {"operation": "native.read", "native_operation": name, "arguments": {}}
                },
            }
        elif name == "terminal.visible":
            route = {"tool": "terminal_control"}
        else:
            route = {"tool": "action_request", "arguments": {"request": {"operation": name}}}

        provider = row.get("platform")
        availability = {"state": "not_probed"}
        if provider is not None:
            technical = provider.get("technical_available", provider.get("available"))
            availability = {
                "state": "technically_available" if technical else "technically_unavailable",
                "provider_id": provider["provider_id"],
                "provider_eligible_for_submission": provider["eligible_for_submission"],
            }
        overview[name] = {
            "capability": row["capability"],
            "effect": row["effect"],
            "permission_decision": {
                field: permission[field]
                for field in ("authorized", "automatic", "approval_required", "reason")
            },
            "availability": availability,
            "route": route,
            **{
                k: row[k]
                for k in ("phase_seconds", "read_query_limits", "execution_budget_seconds")
                if row.get(k) is not None
            },
        }
    return overview


def snapshot(bridge, principal):
    policy, observed, current_permissions, platform, revision = _snapshot_facts(bridge, principal)
    linux_direct = current_platform().name == "linux"
    return {
        "version": __version__,
        "instance_id": bridge.runtime["instance_id"],
        "principal": principal,
        "revision": revision,
        "permission_revision": current_permissions,
        "platform": platform,
        "capabilities": sorted(policy.capabilities),
        "refresh": {
            "on": [
                "connection",
                "version",
                "instance",
                "permissions",
                "terminal_session",
                "platform",
            ],
            "tools_list": (
                "explicit tools/list is fresh; stdio call schemas cached <=30s "
                "with epoch/notification invalidation"
            ),
            "client_action": (
                "Refresh tools/list and operation_catalog when revision changes; "
                "never replay writes"
            ),
        },
        "file_transfer": {
            "enabled": bridge.config.file_transfer.enabled,
            "source_access": (
                "explicit host-selected file params or authorized exports; "
                "no Library-wide enumeration"
            ),
            "prepare_permission": decision(bridge.config, principal, "files.prepare"),
            "transfer_permission": decision(bridge.config, principal, "files.transfer"),
            "inspect_permission": decision(bridge.config, principal, "files.inventory"),
            "receiver_protocol": "threaddesk.library.receive.v1",
            "receiver_availability": getattr(
                bridge.file_transfers.receiver, "availability", "not_probed"
            )
            if bridge.config.threaddesk.enabled
            else "disabled",
            "success_condition": (
                "stored plus validated durable receipt; "
                "transferred bytes alone are not import success"
            ),
        },
        "keyboard": {
            "tool": "keyboard_control",
            "operation": "keyboard.control",
            "profile_required": False,
            "event_subscription_required": False,
            "target_selection": "application name, exact PID/start pair, or fresh foreground app",
            "target_inspection": "automatic before native input",
            "permission": decision(bridge.config, principal, "keyboard.control"),
            "os_permission_requested_automatically": False,
            "success_scope": "native posting evidence; application processing is not confirmed",
        },
        "direct_terminal": {
            "tool": "terminal_control",
            "operation": "terminal.visible",
            "legacy_terminal_execute_route": (
                "linux_owned_pty" if linux_direct else "visible_terminal"
            )
            if direct_terminal_required(bridge.config, principal)
            else "managed_process",
            "rule_scope": (
                "ChatGPT direct KiraBridge terminal control; not internal Codex/Grok execution"
            ),
            "selection": "fresh short-lived owned PTY; exact argv; no existing session selected"
            if linux_direct
            else "confirmed idle visible shell; otherwise a separate visible window",
            "create_if_needed_scope": "macOS visible window only",
            "hidden_fallback": False,
            "permission": decision(bridge.config, principal, "terminal.visible"),
            "new_window_permission": decision(bridge.config, principal, "session.open"),
            "window_authorization": (
                "approved exact task or existing automatic grant; no second local-only token"
            ),
            "threaddesk": "separate optional access path; never a direct-terminal substitute",
        },
        "terminal_observation": {
            **(observed or {"status": "not_probed", "sessions": []}),
            "freshness": "cached" if observed and "observed_at" in observed else "not_probed",
            "usable_for_input": False,
        },
    }


async def live(bridge, principal):
    access = decision(bridge.config, principal, "session.catalog")
    observation = {"status": "not_authorized", "sessions": []}
    if access["authorized"] and access["approval_required"]:
        observation["status"] = "approval_required"
    elif access["authorized"]:
        try:
            catalog = await bridge.terminal_queries.execute(principal, "session.catalog", {})
            observation = {**catalog, "observed_at": time.time()}
        except BridgeError as exc:
            observation = {
                "status": exc.code,
                "error": {"code": exc.code, "message": str(exc)},
                "sessions": [],
            }
        except Exception:
            observation = {"status": "observation_unavailable", "sessions": []}
    # Fingerprints exclude timestamps and raw terminal text. A changed PID/TTY or
    # transport status invalidates discovery even if the saved policy is identical.
    observation["permission_revision"] = permission_revision(bridge.config)
    observation["revision"] = digest({k: v for k, v in observation.items() if k != "observed_at"})
    if not hasattr(bridge, "discovery_observations"):
        bridge.discovery_observations = {}
    bridge.discovery_observations[principal] = observation
    result = snapshot(bridge, principal)
    result["terminal_observation"]["freshness"] = "fresh"
    return result


async def inventory(bridge, principal, *, session=None):
    from kirabridge.agent_manager.cli_versions import inventory as cli_inventory
    from kirabridge.agent_manager.cli_versions import observe_processes
    from kirabridge.session_manager import SessionManager

    policy = bridge.security.principal(principal, "agent.inspect")
    discovery, cli_rows = await asyncio.gather(
        live(bridge, principal),
        cli_inventory(
            bridge.config.agents,
            policy.agents,
            set(),
            cache=bridge.cli_probe_cache,
            cache_max_age=bridge.config.cli_version_probe_seconds,
            process_catalog_complete=False,
        ),
    )
    result = bridge.agents.inventory(policy.agents)
    scoped_profiles = {
        grant.profile for grant in bridge.config.workflow_control.openrouter_workers.values()
    }
    for agent in result["agents"]:
        if agent.get("kind") != "openrouter_api":
            continue
        if agent["id"] in scoped_profiles:
            await _scoped_openrouter_inventory(bridge, agent, session)
        else:
            catalog = await bridge.agents.openrouter_model_catalog(agent["id"])
            _apply_tollgate_model_catalog(agent, catalog)
    observation = discovery["terminal_observation"]
    rows = observation.get("sessions", [])
    transport_observations = observation.get("transport_observations", {})

    process_names = {
        Path(str(process.get("name", ""))).name.lower()
        for row in rows
        if transport_observations.get(SessionManager._catalog_transport(row["pane_id"]), {}).get(
            "catalog_status"
        )
        == "complete"
        for process in row.get("processes", [])
        if isinstance(process, dict) and process.get("name")
    }
    observe_processes(cli_rows, process_names, observation.get("catalog_status") == "complete")
    # CLI versions are audit observations only; they never notify, gate or block.
    _record_cli_versions(bridge, cli_rows)
    for agent in result["agents"]:
        binding = bridge.config.visible_handoffs.bindings.get(agent["id"])
        if observation["status"] in {"not_authorized", "approval_required"}:
            binding_state = observation["status"]
        elif binding is None:
            binding_state = "unbound"
        else:
            transport = SessionManager._catalog_transport(binding.pane_id)
            binding_state = transport_observations.get(transport, {}).get(
                "catalog_status", "not_observed"
            )
            if binding_state == "complete":
                matches = sum(
                    SessionManager.binding_matches(row, binding, agent["id"]) for row in rows
                )
                binding_state = "identity_observed" if matches == 1 else "visible_target_changed"
        agent["visible_handoff"] = {
            "binding_configured": binding is not None,
            "state": binding_state,
            "input_readiness": "not_probed; read the exact current session before input",
            "permission": decision(bridge.config, principal, "agent.execute"),
            "next_step": "Use terminal_control for direct shell work. Agent handoffs require "
            "the current operator-assigned agent window; grants alone do not confirm identity.",
        }
    return {**result, "cli_inventory": cli_rows, "discovery": discovery}


async def _scoped_openrouter_inventory(bridge, agent, session):
    """Worker profiles require live session scope and current, matching prices."""
    from kirabridge.kiros_workspace import _catalog_model_price

    authority = bridge.kiros_openrouter_authority
    allowed = (
        await asyncio.to_thread(authority.selectable_models, session, agent["id"])
        if authority
        else set()
    )
    from kirabridge.openrouter_models import OPENROUTER_TOOL_MODELS

    bound = authority and getattr(authority, "bound_profile", lambda _: False)(agent["id"])
    if bound and session:
        bound = bool(
            len(allowed) == 1
            and await asyncio.to_thread(
                authority.verified_bound_access, session, next(iter(allowed))
            )
        )
    if bound:
        agent["authentication_status"] = "session_required" if not session else "unknown"
        for item in agent.get("blocked_models", []):
            if item["id"] in allowed and item.get("paid") is True:
                agent["selectable_models"].append(
                    dict(id=item["id"], paid=True, tools=item["id"] in OPENROUTER_TOOL_MODELS)
                )
    _apply_scoped_model_catalog(agent, allowed)
    expected = {choice["id"]: not choice["paid"] for choice in agent["selectable_models"]}
    if not expected:
        _apply_scoped_model_catalog(agent, set())
        return

    catalog = await bridge.agents.tollgate_model_catalog.read_openrouter(sorted(expected))
    if (
        bridge.kiros_openrouter_authority is not authority
        or await asyncio.to_thread(authority.selectable_models, session, agent["id"]) != allowed
    ):
        _apply_scoped_model_catalog(agent, set())
        return
    rows = []
    sync = catalog.get("sync")
    if (
        catalog.get("status") == "available"
        and isinstance(sync, dict)
        and sync.get("synced") is True
        and sync.get("stale_warning") is False
    ):
        for row in catalog.get("models", []):
            model = row.get("model")
            if row.get("provider") != "openrouter" or "text" not in row["capabilities"]:
                continue
            price = _catalog_model_price(row) if model in expected else None
            if price is not None and price["free"] == expected[model]:
                rows.append(row)
    if bound:
        if (
            not catalog.get("catalog_revision")
            or len(rows) != 1
            or sum(row.get("model") in allowed for row in catalog["models"]) != 1
        ):
            rows = []
        elif await asyncio.to_thread(authority.verified_bound_access, session, rows[0]["model"]):
            agent["authentication_status"] = "verified"
            agent["blocked_models"] = [
                x for x in agent.get("blocked_models", []) if x["id"] not in allowed
            ]
        else:
            rows = []
    # A worker must never fall back to local choices on a stale or unavailable catalogue.
    _apply_scoped_model_catalog(agent, {row["model"] for row in rows})
    _apply_tollgate_model_catalog(agent, {**catalog, "models": rows})


def _apply_scoped_model_catalog(agent, allowed):
    agent["selectable_models"] = [row for row in agent["selectable_models"] if row["id"] in allowed]
    if agent["configured_model"] not in allowed:
        agent["configured_model"] = None


def _apply_tollgate_model_catalog(agent, catalog):
    """Keep local route policy separate while presenting only current TollGate models."""
    catalog = (
        dict(catalog)
        if isinstance(catalog, dict)
        else {
            "schema": "kirabridge.tollgate-model-catalog.v1",
            "source": "tollgate",
            "status": "unavailable",
            "reason": "invalid_catalog_response",
            "models": [],
        }
    )
    agent["model_catalog"] = catalog
    if catalog.get("status") != "available":
        catalog["selection_source"] = "local_route_policy_fallback"
        return

    by_id = {
        item["model"]: item
        for item in catalog.get("models", [])
        if isinstance(item, dict)
        and item.get("provider") == "openrouter"
        and isinstance(item.get("model"), str)
    }
    selected = []
    for choice in agent.get("selectable_models", []):
        if not isinstance(choice, dict) or not isinstance(choice.get("id"), str):
            continue
        item = by_id.get(choice["id"])
        if item is None or "text" not in set(item.get("capabilities") or []):
            continue
        selected.append(
            {
                **choice,
                "provider": item["provider"],
                "capabilities": list(item["capabilities"]),
                "context_tokens": item.get("context_tokens"),
                "max_output_tokens": item.get("max_output_tokens"),
                "lifecycle": item.get("lifecycle"),
                "retire_on": item.get("retire_on"),
                "successor": item.get("successor"),
                "prices": list(item.get("prices") or []),
                "catalog_revision": catalog.get("catalog_revision"),
                # Local tool-call permission remains an independent KiraBridge policy.
                "tools": choice.get("tools") is True
                and "tools" in set(item.get("capabilities") or []),
            }
        )
    agent["selectable_models"] = selected
    catalog["selection_source"] = "tollgate_catalog_intersected_with_local_route_policy"
    catalog["selectable_count"] = len(selected)


def _record_cli_versions(bridge, rows):
    """Record one stable installation-set observation per CLI."""
    store = bridge.store
    changed = []
    grouped = {}
    for row in rows:
        if row.get("version"):
            grouped.setdefault(row["cli"], []).append(row)
    with store.transaction():
        previous_events = store.db.execute(
            "SELECT metadata FROM audit WHERE kind IN "
            "('cli.version_observed','cli.version_changed','cli.compatibility_changed') "
            "ORDER BY seq DESC LIMIT 512"
        ).fetchall()
        previous_by_cli = {}
        for event in previous_events:
            try:
                metadata = json.loads(event["metadata"])
            except (TypeError, ValueError):
                continue
            cli = metadata.get("cli")
            if isinstance(cli, str):
                previous_by_cli.setdefault(cli, metadata)
        for cli, candidates in grouped.items():
            prior = previous_by_cli.get(cli)
            primary = min(
                candidates,
                key=lambda row: (row.get("search_order", 0), row["executable"]),
            )
            installations = sorted(
                (
                    {
                        "executable": row["executable"],
                        "version": row["version"],
                        "compatibility": row["compatibility"]["status"],
                    }
                    for row in candidates
                ),
                key=lambda row: (row["executable"], row["version"], row["compatibility"]),
            )
            current = {
                "cli": cli,
                "version": primary["version"],
                "executable": primary["executable"],
                "probe_status": primary["probe_status"],
                "compatibility": primary["compatibility"]["status"],
                "installations": installations,
            }
            has_unsupported = any(item["compatibility"] == "unsupported" for item in installations)

            # Upgrade old single-installation audit records silently. The new
            # complete inventory becomes the baseline, preventing a one-time
            # schema migration from looking like a CLI installation change.
            legacy_prior = prior is not None and not isinstance(prior.get("installations"), list)
            if legacy_prior:
                store.audit("cli.version_observed", "service", None, current)
                continue

            previous_installations = prior.get("installations", []) if prior else []
            previous_identity = {
                (item.get("executable"), item.get("version"))
                for item in previous_installations
                if isinstance(item, dict)
            }
            current_identity = {(item["executable"], item["version"]) for item in installations}
            previous_compatibility = {
                (item.get("executable"), item.get("compatibility"))
                for item in previous_installations
                if isinstance(item, dict)
            }
            current_compatibility = {
                (item["executable"], item["compatibility"]) for item in installations
            }
            if prior and previous_identity == current_identity:
                if previous_compatibility == current_compatibility:
                    continue
                kind = "cli.compatibility_changed"
            elif prior:
                kind = "cli.version_changed"
            else:
                kind = "cli.version_observed"
            store.audit(kind, "service", None, current)
            if prior or has_unsupported:
                changed.append(
                    {
                        "event": kind if prior else "cli.compatibility",
                        "previous": prior,
                        "current": current,
                    }
                )
    return changed
