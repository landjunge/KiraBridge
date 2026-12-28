"""Private Family launcher contract for PTYs owned by the KirOS workspace."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import stat
import subprocess
import sys
import time
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from kirabridge import paths
from kirabridge.agent_manager.full_access import bridge_server, opencode_settings
from kirabridge.bridge_core.config import load_config, private_directory
from kirabridge.bridge_core.models import BridgeError, digest
from kirabridge.cli_adapters import adapter_for
from kirabridge.local_runtime import peer
from kirabridge.mcp_gateway.client import MCPClientPool
from kirabridge.operator_control import kiros_launch_choices, visible_cli_kind
from kirabridge.process_lifecycle import process_generation, same_generation
from kirabridge.session_identity import (
    ENVIRONMENT,
    SESSION_ID,
    credential_path,
    header_from_environment,
)

CLI_KINDS = {
    "codex": {"codex"},
    "opencode": {"opencode"},
    "claude": {"claude_code"},
    "qwen": {"qwen_acp"},
    "grok": {"grok_acp", "grok_structured"},
    "kiros": {"kiros"},
}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}")
TOLLGATE_CLI_PROVIDERS = {
    "codex": "codex",
    "claude": "claude",
    "qwen": "qwen",
    "grok": "grok",
    "kiros": "openrouter",
    "opencode": "opencode_zen",
}
OPENCODE_CATALOG_PROVIDERS = {"opencode": "opencode_zen", "opencode-go": "opencode_go"}
# Display labels from the OpenCode 1.4.4 offline Zen inventory. TollGate must
# independently confirm each model and its price before these labels are exposed.
OPENCODE_ZEN_PICKER_LABELS = {
    "Big Pickle": "opencode/big-pickle",
    "MiniMax M2.5 Free": "opencode/minimax-m2.5-free",
    "Nemotron 3 Super Free": "opencode/nemotron-3-super-free",
}


def _native_model_document(path):
    """Read model metadata created by the CLI without starting it or reading credentials."""
    maximum = 2 * 1024 * 1024
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            before = os.fstat(source.fileno())
            if (
                not stat.S_ISREG(before.st_mode)
                or before.st_uid != os.getuid()
                or before.st_size > maximum
            ):
                return {}
            raw = source.read(maximum + 1)
            after = os.fstat(source.fileno())
            if len(raw) != before.st_size or before.st_mtime_ns != after.st_mtime_ns:
                return {}
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _codex_native_models():
    home = Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex").expanduser()
    if not codex_home.is_absolute():
        return ()
    rows = _native_model_document(codex_home / "models_cache.json").get("models")
    return (
        tuple(row for row in rows if isinstance(row, dict) and row.get("visibility") == "list")
        if isinstance(rows, list)
        else ()
    )


def _codex_priced_labels(rows, priced_models):
    labels = {}
    seen_models = set()
    duplicates = set()
    for row in rows:
        model, label = row.get("slug"), row.get("display_name")
        if not isinstance(model, str) or not isinstance(label, str):
            continue
        if (
            MODEL.fullmatch(model) is None
            or re.fullmatch(r"GPT-[A-Za-z0-9. -]{1,120}", label) is None
        ):
            continue
        if label in labels or model in seen_models:
            duplicates.update((model, labels.get(label)))
        labels[label] = model
        seen_models.add(model)
    return {
        label: model
        for label, model in labels.items()
        if model in priced_models and model not in duplicates
    }


def _claude_priced_labels(candidate_models, priced_models):
    labels = {}
    seen = set()
    ambiguous = set()
    for model in candidate_models:
        match = re.fullmatch(r"claude-(opus|fable|sonnet|haiku)-(\d+)-(\d+)(-\d{8})?", model)
        if match is None:
            continue
        family, major, minor, dated = match.groups()
        label = f"{family.title()} {major}.{minor}"
        if label in seen:
            ambiguous.add(label)
        seen.add(label)
        if not dated and model in priced_models:
            labels[label] = model
    return {label: model for label, model in labels.items() if label not in ambiguous}


def _native_model_ids(cli):
    home = Path.home()
    if cli == "claude":
        data = _native_model_document(home / ".claude/settings.json").get("modelSettings")
        return tuple(data) if isinstance(data, dict) else ()
    if cli == "qwen":
        data = _native_model_document(home / ".qwen/settings.json")
        security, providers = data.get("security"), data.get("modelProviders")
        if not isinstance(security, dict) or not isinstance(providers, dict):
            return ()
        auth = security.get("auth")
        selected = auth.get("selectedType") if isinstance(auth, dict) else None
        rows = providers.get(selected) if isinstance(selected, str) else None
        return (
            tuple(row.get("id") for row in rows if isinstance(row, dict))
            if isinstance(rows, list)
            else ()
        )
    return ()


def _saved_model_access(workspace_id, member_id, load_workspace=None):
    if load_workspace is None:
        from kiros.errors import KirosError
        from kiros.host import load

        try:
            workspace = load()
        except KirosError as error:
            raise ValueError("KirOS workspace state could not be verified") from error
    else:
        workspace = load_workspace()
    matches = [
        member
        for team in workspace["teams"]
        if UUID(team["id"]) == workspace_id
        for member in team["members"]
        if UUID(member["id"]) == member_id
    ]
    if len(matches) != 1:
        raise ValueError("Unknown or ambiguous KirOS profile")
    return matches[0]


def _scoped_choices(config, lane, account, reference, engine):
    from kirabridge.agent_manager.openrouter_vault import bound_models
    from kirabridge.bridge_core.config import is_kiros_local, is_vault_reference

    if is_vault_reference(reference) or is_kiros_local(reference):
        return bound_models(config, lane, account, reference)
    return kiros_launch_choices({lane.profile: engine})["model"][1:]


def _launch_access_profile(config, cli, team, member_id, model):
    if member_id is None:
        return None
    try:
        member_uuid = UUID(str(member_id))
        member = _saved_model_access(team, member_uuid)
    except (ImportError, OSError, TypeError, ValueError, KeyError) as error:
        raise BridgeError(
            "model_invalid", "The saved KirOS member could not be verified"
        ) from error

    if member.get("executionHost", "mac") != "mac":
        raise BridgeError("profile_unavailable", "This member cannot launch in a local terminal")
    lane = config.workflow_control.openrouter_workers.get(member_uuid)
    access = member.get("accessReference")
    if access is None and lane is None:
        return None
    if cli != "kiros":
        raise BridgeError("model_invalid", "This CLI cannot launch with the saved TollGate access")
    if lane is None:
        raise BridgeError(
            "model_invalid", "The saved KirOS model and access could not be confirmed"
        )
    try:
        profile = config.agents[lane.profile]
        policy = config.principals["kiros"]
        ref = lane.accounts[access["accessID"]]
        routes = profile.openrouter_credential_routes or {}
        if (
            lane.workspace_id == team
            and member["cli"] == cli
            and member["model"] == model
            and access["providerID"] == "openrouter"
            and profile.kind == "openrouter_api"
            and lane.profile in policy.agents
            and model in routes
            and any(source.reference == ref for source in routes[model].sources)
            and model in _scoped_choices(config, lane, access["accessID"], ref, profile)
        ):
            return lane.profile
    except (ImportError, OSError, TypeError, ValueError, KeyError):
        pass
    raise BridgeError("model_invalid", "The saved KirOS model and access could not be confirmed")


def _chatgpt_login(executable):
    """Observe the native CLI login without fetching credentials or invoking a model."""
    env = {
        k: os.environ[k]
        for k in ("HOME", "CODEX_HOME", "PATH", "LANG", "LC_ALL")
        if k in os.environ
    }
    try:
        result = subprocess.run(
            [str(executable), "login", "status"],
            env=env,
            cwd=Path.home(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return (
        result.returncode == 0
        and (result.stdout + result.stderr).strip() == b"Logged in using ChatGPT"
    )


def _claude_subscription(executable):
    """Observe the subscription through the CLI without returning account data."""
    import getpass

    env = {k: os.environ[k] for k in ("HOME", "LANG", "LC_ALL") if k in os.environ}
    try:
        # The native helper intentionally starts with a minimal environment.
        env["USER"] = getpass.getuser()
        status = subprocess.run(
            [str(executable), "auth", "status", "--json"],
            env=env,
            cwd=Path.home(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=6,
        )
        if status.returncode or len(status.stdout) > 16384:
            return False
        data = json.loads(status.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired, KeyError):
        return False
    return (
        isinstance(data, dict)
        and data.get("loggedIn") is True
        and data.get("authMethod") == "claude.ai"
        and data.get("apiProvider") == "firstParty"
        and not data.get("apiKeySource")
        and data.get("subscriptionType") in ("pro", "max", "team", "enterprise")
    )


def _catalog_model_price(row, *, chatgpt=False, claude=False):
    from kirabridge.model_router.router import _usd_per_mtok

    prices = row.get("prices") or []
    inp, out = (_usd_per_mtok(prices, component) for component in ("input", "output"))
    if inp is None or out is None:
        return None
    extras = {
        price["component"] for price in prices if price["component"] not in {"input", "output"}
    }
    if claude and extras and extras <= {"cache_read", "cache_write"}:
        # Reference only. Keep the highest verified tier for each component.
        rates = {name: _usd_per_mtok(prices, name) for name in sorted(extras)}
        if None in rates.values():
            return None
        return {
            "free": False,
            "input": str(inp),
            "output": str(out),
            **{name: str(amount) for name, amount in rates.items()},
        }
    if chatgpt and extras == {"cache_read"}:
        cache = _usd_per_mtok(prices, "cache_read")
        if cache is None:
            return None
        return {
            "free": inp == out == cache == 0,
            "input": str(inp),
            "output": str(out),
            "cache_read": str(cache),
        }
    if any(_usd_per_mtok(prices, component) != 0 for component in extras):
        return None
    return {"free": inp == out == 0, "input": str(inp), "output": str(out)}


def _model_access_is_current(
    config, workspace_id, member_id, load_workspace, provider, account, binding
):
    try:
        member = _saved_model_access(workspace_id, member_id, load_workspace)
    except (ImportError, OSError, TypeError, ValueError, KeyError):
        return False
    lane = config.workflow_control.openrouter_workers.get(member_id)
    policy = config.principals.get("kiros")
    return (
        member.get("cli") == "kiros"
        and member.get("accessReference") == {"providerID": provider, "accessID": account}
        and lane is not None
        and policy is not None
        and lane.profile in policy.agents
        and digest({"account": account, "lane": lane.model_dump(mode="json")}) == binding
    )


async def member_models(
    cli,
    config,
    *,
    reader=None,
    workspace_id=None,
    member_id=None,
    load_workspace=None,
    live_picker=False,
    native_catalog=False,
):
    """Offer only TollGate models that also have a configured launch route."""
    from kirabridge.agent_manager.tollgate_catalog import (
        MAX_MODEL_CANDIDATES,
        TollGateModelCatalogReader,
    )
    from kirabridge.model_router.router import _RETIRED
    from kirabridge.openrouter_models import OPENROUTER_FREE_MODELS

    provider = TOLLGATE_CLI_PROVIDERS[cli]
    result = {"cli": cli, "status": "unavailable", "models": [], "credential_status": "unverified"}
    profile = config.agents.get(cli)
    if profile is None or profile.kind not in CLI_KINDS[cli]:
        return result
    if cli not in {"kiros", "grok"} and visible_cli_kind(cli, profile) != cli:
        return result
    opencode_route = None
    if cli == "opencode":
        opencode_route, separator, _ = (profile.model or "").partition("/")
        if not separator or opencode_route not in OPENCODE_CATALOG_PROVIDERS:
            return {**result, "reason": "opencode_provider_unsupported"}
        provider = OPENCODE_CATALOG_PROVIDERS[opencode_route]
    scoped = None
    access_binding = None
    member = None
    if workspace_id is not None or member_id is not None:
        try:
            member = _saved_model_access(workspace_id, member_id, load_workspace)
        except Exception:
            return result
        if member.get("cli") != cli:
            return result
        if live_picker and (
            not isinstance(member.get("model"), str)
            or member["model"].partition("/")[0] != opencode_route
        ):
            return result
        access = member.get("accessReference")
        lane = config.workflow_control.openrouter_workers.get(member_id)
        if access is not None or lane is not None:
            account = access.get("accessID") if isinstance(access, dict) else None
            if (
                cli != "kiros"
                or not isinstance(account, str)
                or access.get("providerID") != provider
                or lane is None
                or lane.workspace_id != workspace_id
                or account not in lane.accounts
            ):
                return result
            engine = config.agents.get(lane.profile)
            policy = config.principals.get("kiros")
            if (
                engine is None
                or engine.kind != "openrouter_api"
                or policy is None
                or lane.profile not in policy.agents
            ):
                return result
            from kirabridge.agent_manager.tollgate_gate import read_account_balance

            reference = lane.accounts[account]
            scoped = reference, engine
            access_binding = digest({"account": account, "lane": lane.model_dump(mode="json")})
            result["account_balance"] = await asyncio.to_thread(
                read_account_balance,
                config.workflow_control,
                account,
                reference,
            )
            if not _model_access_is_current(
                config, workspace_id, member_id, load_workspace, provider, account, access_binding
            ):
                result.pop("account_balance", None)
                return result

    if live_picker and (
        cli != "opencode"
        or opencode_route != "opencode"
        or workspace_id is None
        or member_id is None
    ):
        return result
    codex_models = _codex_native_models() if cli == "codex" else ()
    chatgpt = False
    claude = False
    if native_catalog and cli == "claude" and not live_picker:
        _, exe = executable_for(cli, config, None)
        claude = await asyncio.to_thread(_claude_subscription, exe)
        if claude:
            result["credential_status"] = "claude_subscription"
    if native_catalog and cli == "codex":
        if not codex_models:
            return result
        _, exe = executable_for(cli, config, None)
        chatgpt = await asyncio.to_thread(_chatgpt_login, exe)
        if not chatgpt:
            return {**result, "credential_status": "chatgpt_login_required"}
    if scoped is not None:
        reference, engine = scoped
        selectable = _scoped_choices(config, lane, account, reference, engine)
        routes = {
            model: model
            for model, route in (engine.openrouter_credential_routes or {}).items()
            if model in selectable
            and any(source.reference == reference for source in route.sources)
        }
    elif cli == "kiros":
        routes = {model: model for model in kiros_launch_choices(config.agents)["model"][1:]}
    else:
        native = (
            tuple(row.get("slug") for row in codex_models)
            if cli == "codex"
            else _native_model_ids(cli)
        )
        candidates = ((profile.model,) if profile.model and not chatgpt else ()) + native
        if cli == "claude" and member is not None:
            candidates += (member.get("model"),)
        routes = {}
        for model in candidates:
            if not isinstance(model, str) or MODEL.fullmatch(model) is None:
                continue
            if cli == "opencode":
                # Preserve the configured provider-qualified route.
                prefix, sep, model_id = model.partition("/")
                if not sep or prefix != opencode_route or not model_id:
                    continue
            else:
                model_id = model
            routes[model_id] = model
    if live_picker:
        routes = {route.split("/", 1)[1]: route for route in OPENCODE_ZEN_PICKER_LABELS.values()}
    if not routes:
        return result
    if reader is None:
        reader = TollGateModelCatalogReader(config.workflow_control)
    ids = list(routes)
    matches = set()
    pricing = {}
    tool_models = []
    revision = None
    for offset in range(0, len(ids), MAX_MODEL_CANDIDATES):
        page = ids[offset : offset + MAX_MODEL_CANDIDATES]
        catalog = await reader.read_provider(provider, page)
        if scoped is not None and not _model_access_is_current(
            config,
            workspace_id,
            member_id,
            load_workspace,
            provider,
            account,
            access_binding,
        ):
            result.pop("account_balance", None)
            return result
        if catalog.get("reason") == "tollgate_package_mismatch":
            return {**result, "reason": "tollgate_package_mismatch"}
        sync = catalog.get("sync") or {}
        current_revision = catalog.get("catalog_revision")
        if (
            catalog["status"] != "available"
            or sync.get("stale_warning")
            or not current_revision
            or (revision is not None and revision != current_revision)
        ):
            return result
        revision = current_revision
        rows = {}
        ambiguous = set()
        for row in catalog["models"]:
            model = row["model"]
            if model in page and row.get("provider") == provider:
                if model in rows:
                    ambiguous.add(model)
                rows[model] = row
        for model, row in rows.items():
            if (
                model in ambiguous
                or "text" not in row.get("capabilities", [])
                or str(row.get("lifecycle") or "").lower() in _RETIRED
            ):
                continue
            price = _catalog_model_price(row, chatgpt=chatgpt, claude=claude)
            if price is None or (live_picker and not price["free"]):
                continue
            if scoped is not None and (
                price["free"] != (row["model"] in OPENROUTER_FREE_MODELS)
                or (not price["free"] and not scoped[1].openrouter_allow_paid)
            ):
                continue
            if (
                scoped
                and "tools" in row["capabilities"]
                and sync.get("synced") is True
                and sync.get("stale_warning") is False
            ):
                tool_models.append(routes[model])
            pricing[routes[row["model"]]] = price
            matches.add(row["model"])
    labels = (
        {label: model for label, model in OPENCODE_ZEN_PICKER_LABELS.items() if model in pricing}
        if live_picker
        else _codex_priced_labels(codex_models, pricing)
    )
    if chatgpt:
        matches.intersection_update(labels.values())
        pricing = {m: price for m, price in pricing.items() if m in matches}
        result["credential_status"] = "chatgpt_login"
    if cli == "claude":
        labels = _claude_priced_labels(routes.values(), pricing)
    return {
        **result,
        "status": "available",
        "models": [routes[key] for key in ids if key in matches],
        **({"native_model_labels": labels} if labels else {}),
        **({"pricing": pricing} if pricing else {}),
        **({"tool_models": tool_models} if tool_models else {}),
        **(
            {"credential_status": "configured_access", "access_binding": access_binding}
            if scoped is not None
            else {}
        ),
    }


def work_directory(team: UUID) -> Path:
    return paths.application_work_dir("KirOS") / str(team)


def cli_arguments(cli, model, session_file, bridge):
    args = ["--model", model] if model else []
    if not session_file or cli == "opencode":
        return args
    if cli == "kiros":
        return [*args, "--session-file", session_file]
    if bridge is None:
        return args
    spec = {**bridge, "env": {ENVIRONMENT: session_file}}
    if cli == "claude":
        return [*args, "--mcp-config", json.dumps({"mcpServers": {"kirabridge": spec}})]
    settings = {
        "command": spec["command"],
        "args": spec["args"],
        f"env.{ENVIRONMENT}": session_file,
    }
    for key, value in settings.items():
        args.extend(("-c", f"mcp_servers.kirabridge.{key}={json.dumps(value)}"))
    return args


def executable_for(cli, config, bundled_kiros):
    profile = config.agents.get(cli)
    if not profile or profile.kind not in CLI_KINDS[cli]:
        raise BridgeError("profile_unavailable", "No configured interactive CLI profile")
    # KirOS uses the attested bundle. Grok's managed kinds have no operator-card launcher.
    if cli not in {"kiros", "grok"} and visible_cli_kind(cli, profile) != cli:
        raise BridgeError("profile_unavailable", "The configured profile is not interactive")
    configured = bundled_kiros if cli == "kiros" else profile.executable
    executable = Path(configured or "")
    if not executable.is_absolute():
        raise BridgeError("executable_unavailable", "No absolute executable in the CLI profile")
    try:
        executable = executable.resolve(strict=True)
    except OSError as error:
        raise BridgeError("executable_unavailable", "The configured CLI is missing") from error
    if not executable.is_file() or not os.access(executable, os.X_OK):
        raise BridgeError("executable_unavailable", "The configured CLI is not runnable")
    return profile, executable


async def daemon(tool, arguments, config):
    # The Family host is the owner, even if launched from an authenticated child.
    async with MCPClientPool(call_timeout=6) as pool:
        await pool.connect(replace(peer(config, "local"), session=None))
        response = await pool.call("daemon", tool, arguments)
    result = response.structuredContent
    if response.isError or not isinstance(result, dict) or result.get("error"):
        raise BridgeError("identity_unavailable", "KiraBridge could not manage this CLI identity")
    return result


def _worker_peer(config, session_id):
    if not SESSION_ID.fullmatch(session_id):
        raise BridgeError("session_unauthorized", "Invalid worker session")
    principal = session_id.split("#", 1)[0]
    session_file = credential_path(config.data_dir, session_id)
    header = header_from_environment({ENVIRONMENT: str(session_file)})
    if not header or header.partition(":")[0] != session_id:
        raise BridgeError("session_unauthorized", "Unexpected worker session credential")
    return principal, replace(peer(config, principal), session=header)


async def worker_inbox(config, team_id, session_id):
    """Read the existing team channel with the same credential as the owned worker."""
    principal, connection = _worker_peer(config, session_id)
    async with MCPClientPool(call_timeout=6) as pool:
        await pool.connect(connection)
        response = await pool.call(
            "daemon", "team_messages", {"team_id": team_id, "limit": 4, "session_inbox": True}
        )
    result = response.structuredContent
    if response.isError or not isinstance(result, dict) or result.get("session") != session_id:
        raise BridgeError("inbox_unavailable", "Worker inbox could not be read")
    return {
        "session": session_id,
        "messages": [
            {
                "id": row["id"],
                "sender": row["sender"],
                "body": row["body"][:1200],
                "acknowledged": row["acknowledged"] is not None,
                "fresh": (
                    row["acknowledged"] is None
                    and row["worker_notice"] == 1
                    and 0 <= time.time() - row["created"] < 30
                ),
            }
            for row in result["messages"]
            if row["team_id"] == team_id
            and row["recipient"] == principal
            and row["recipient_session"] == session_id
        ],
    }


async def claim_worker_turn(config, team_id, session_id, message_id, nonce):
    _, connection = _worker_peer(config, session_id)
    request = {
        "visible_worker": True,
        "team_id": team_id,
        "recipient_session": session_id,
        "message_id": message_id,
        "nonce": nonce,
    }
    async with MCPClientPool(call_timeout=6) as pool:
        await pool.connect(connection)
        response = await pool.call("daemon", "team_turn_claim", {"request": request})
    return {
        "confirmed": not response.isError
        and response.structuredContent == {**request, "state": "newly_claimed"}
    }


def _host_registry():
    """The shared KirOS session registry, when the bundled KirOS provides it.

    The native surface keeps its own PTY; this registry only shares the canonical
    session identity so the Python host adopts the same session instead of starting
    a second one. Absent or older KirOS leaves the launch unchanged (best effort).
    """
    try:
        from kiros import host_session

        if hasattr(host_session, "register_external"):
            return host_session
    except Exception:
        pass
    return None


def team_host_sessions(team_id, legacy_observer=None):
    """Project only the local KirOS workspace explicitly linked to this Bridge team."""
    try:
        from kiros import host, host_overview
        from kiros.errors import KirosError
    except ImportError:
        return {"source_status": "unavailable", "reason": "kiros_overview_unavailable"}

    try:
        workspace = host.load()
    except KirosError:
        return {"source_status": "unavailable", "reason": "kiros_workspace_unreadable"}
    teams = [team for team in workspace["teams"] if team.get("bridgeTeamID") == team_id]
    if len(teams) != 1:
        reason = "kiros_team_unlinked" if not teams else "kiros_team_ambiguous"
        return {"source_status": "unavailable", "reason": reason}

    team = teams[0]
    saved_models = {member["id"]: member.get("model") for member in team.get("members", [])}
    overview = host_overview.collect(workspace, teams)
    rows = overview["teams"][0]["profiles"]
    legacy_sessions = {
        row["session"]["id"]
        for row in rows
        if row["reason"] == "pid_missing"
        and row["session"]
        and row["session"]["owner"] == "swift"
        and row["session"]["bridge_session"] == row["session"]["id"]
    }
    legacy = legacy_observer(legacy_sessions) if legacy_sessions and legacy_observer else {}
    profiles = []
    for row in rows:
        session = row["session"]
        profiles.append(
            {
                **{
                    key: row[key] for key in ("member_id", "name", "cli", "role", "state", "reason")
                },
                "model": saved_models.get(row["member_id"]),
                "session": (
                    {key: session[key] for key in ("id", "pid", "generation", "started")}
                    if session
                    else None
                ),
                "work_state": "unknown",
            }
        )
        if sys.platform == "darwin":
            key = f"{team['id'].lower()}.{row['member_id'].lower()}"
            profiles[-1]["profile_control_id"] = f"kiros.profile.{key}"
            profiles[-1]["profile_tabs_id"] = f"kiros.profile-tabs.{key}"
            profiles[-1]["sessions_segment_index"] = 2
            model = saved_models.get(row["member_id"])
            if model:
                signature = sha256("\0".join((row["cli"], row["role"], model)).encode()).hexdigest()
                profiles[-1]["start_control_id"] = f"kiros.start.{key}.{signature}"
        if (
            session
            and session["id"] in legacy
            and row["reason"] == "pid_missing"
            and session["owner"] == "swift"
            and session["bridge_session"] == session["id"]
        ):
            process = legacy[session["id"]]
            profiles[-1]["legacy_process_observation"] = {
                "pid": process["pid"],
                "generation": f"{process['boot']}:{process['pid']}:{process['birth']}",
            }
    return {
        "source_status": ("observed" if overview["registry"] == "ok" else "unavailable"),
        "workspace_id": team["id"],
        "workspace_revision": digest(team),
        "workspace_name": team.get("name"),
        "workspace_selected": workspace.get("selectedTeamID") == team["id"],
        "profiles": profiles,
    }


def _require_session_owner(current, session_id=None):
    if current is not None and current["id"] != session_id:
        raise BridgeError("session_already_running", "This team member already has a session")


def _register_session(registry, record, claim):
    if not record.get("member_id"):
        return
    if registry is None or not callable(claim):
        raise BridgeError("identity_unavailable", "KirOS requires an exclusive registry")
    current = claim(record)
    if not isinstance(current, dict):
        raise BridgeError("identity_unavailable", "KirOS could not register the session")
    if current.get("id") == record["id"] and (
        any(
            current.get(k) != record[k]
            for k in ("owner", "cli", "team_id", "member_id", "bridge_session")
        )
        or current.get("state") not in {"starting", "running"}
    ):
        raise BridgeError("identity_unavailable", "KirOS registration mismatch")
    return current


def _reservation(row):
    # Both helper processes are direct children of the same Family host.
    return digest([os.getppid(), row])


def report_start(team, member, session, pid, birth, reservation):
    unknown = {"confirmed": False}
    registry = _host_registry()
    if not registry or not SESSION_ID.fullmatch(session) or not reservation:
        return unknown
    team, member = str(team), str(member)
    expected = {
        "id": session,
        "bridge_session": session,
        "cli": session.split("#")[0],
        "team_id": team,
        "member_id": member,
        "owner": "swift",
        "state": "starting",
        "pid": None,
        "generation": None,
        "ended": None,
    }
    first = process_generation(pid) if pid > 1 and birth > 0 else None
    # KirOS d493ff4 register_external is an upsert. Compare and transition
    # under its own lock so a late callback cannot recreate a closed session.
    with registry._registry_lock():
        rows = registry.read_registry()
        matches = [
            row
            for row in rows
            if session in (row.get("id"), row.get("bridge_session"))
            or (
                row.get("state") != "ended"
                and registry.same_workspace_id(row.get("team_id"), team)
                and registry.same_workspace_id(row.get("member_id"), member)
            )
        ]
        if len(matches) != 1:
            return unknown
        row = matches[0]
        if _reservation(row) != reservation or any(row.get(k) != v for k, v in expected.items()):
            return unknown
        current = process_generation(pid) if first else None
        if not (
            same_generation(first, current)
            and current["pid"] == pid
            and current["birth"] == f"{birth // 1000000}.{birth % 1000000:06d}"
            and os.getppid() > 1
            and all(g["ppid"] == os.getppid() and g["pgid"] == pid for g in (first, current))
            and not any(other.get("pid") == pid and other.get("state") != "ended" for other in rows)
        ):
            row.update(state="unconfirmed")
            registry.write_registry(rows)
            return unknown
        generation = f"{current['boot']}:{pid}:{current['birth']}"
        # KirOS compares the age of a running row with the kernel process age.
        # The starting row predates spawn, and publication can lag behind it.
        row.update(
            state="running",
            pid=pid,
            generation=generation,
            owner_confirmed=True,
            reserved_at=row["started"],
            started=float(current["birth"]),
        )
        published = digest(rows)
        registry.write_registry(rows)
        # Recheck before acknowledging. Never roll back somebody else's record.
        if digest(registry.read_registry()) != published:
            return unknown
        final = process_generation(pid)
        if not (
            same_generation(current, final)
            and final["ppid"] == current["ppid"] == os.getppid()
            and final["pgid"] == pid
        ):
            row.update(
                state="unconfirmed", pid=None, generation=None, started=row.pop("reserved_at")
            )
            row.pop("owner_confirmed", None)
            registry.write_registry(rows)
            return unknown
        return {
            "confirmed": True,
            "session": session,
            "team": team,
            "member": member,
            "pid": pid,
            "birth": birth,
            "reservation": reservation,
        }


def _unregister_session(session_id):
    registry = _host_registry()
    if registry is None or not session_id:
        return
    try:
        registry.unregister(session_id)
    except Exception:
        pass


async def prepare(
    cli,
    model,
    team,
    bundled_kiros,
    config,
    *,
    team_id=None,
    member_id=None,
    owner="swift",
    chatgpt_login=False,
    claude_subscription=False,
    call=daemon,
):
    if model is not None and not MODEL.fullmatch(model):
        raise BridgeError("model_invalid", "Invalid CLI model argument")
    profile, executable = executable_for(cli, config, bundled_kiros)
    if claude_subscription:
        if cli != "claude" or not model:
            raise BridgeError("model_invalid", "Claude subscription model required")
        choices = await member_models(cli, config, native_catalog=True)
        if (
            choices.get("credential_status") != "claude_subscription"
            or model not in choices["models"]
        ):
            raise BridgeError("model_invalid", "Confirm the current Claude model and subscription")
    if chatgpt_login:
        if cli != "codex" or not model:
            raise BridgeError("model_invalid", "Codex ChatGPT model required")
        choices = await member_models(cli, config, native_catalog=True)
        if choices.get("credential_status") != "chatgpt_login" or model not in choices["models"]:
            raise BridgeError("model_invalid", "Confirm the current Codex model and ChatGPT login")
    api_profile = _launch_access_profile(config, cli, team, member_id, model)
    if (
        api_profile is None
        and model
        and cli == "kiros"
        and model not in kiros_launch_choices(config.agents)["model"][1:]
    ):
        raise BridgeError("model_invalid", "Model is outside the configured KirOS inventory")
    bridge = None
    if cli in {"claude", "codex", "opencode"} and cli in config.principals and profile.bridge_tools:
        bridge = bridge_server(config._source_path, cli)

    directory = work_directory(team)
    private_directory(directory.parent)
    private_directory(directory)

    if team_id:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", team_id):
            raise BridgeError("team_unavailable", "Invalid KiraBridge Team ID")
        try:
            await call("team_context", {"team_id": team_id}, config)
        except BridgeError as error:
            raise BridgeError("team_unavailable", "KiraBridge Team could not be read") from error
    session_id = session_file = None
    if cli in config.principals:
        registry = _host_registry()
        claim = getattr(registry, "claim_external", None) if member_id else None
        if member_id and not callable(claim):
            raise BridgeError("identity_unavailable", "KirOS requires an exclusive registry")
        registry_team = str(team)
        if claim is not None and owner == "python" and cli == "codex" and team_id:
            # KirOS creates uppercase UUIDs but prepare() receives a parsed UUID.
            # Preserve the exact workspace spelling of this launch before registration.
            context = getattr(registry, "launch_attempt", None)
            attempt = context.get() if context is not None else None
            if isinstance(attempt, dict) and "origin" in attempt:
                origin = attempt["origin"]
                if (
                    not isinstance(team, UUID)
                    or not isinstance(origin, dict)
                    or origin.get("source") != "launch"
                    or origin.get("bridge_team_id") != team_id
                    or attempt.get("cli") != cli
                    or attempt.get("member_id") != member_id
                    or origin.get("member_id") != member_id
                    or attempt.get("team_id") not in (registry_team, registry_team.upper())
                    or origin.get("team_id") != attempt["team_id"]
                ):
                    raise BridgeError("identity_unavailable", "KirOS launch origin mismatch")
                registry_team = attempt["team_id"]
        if claim is not None:
            _require_session_owner(
                registry.find_active(registry.read_registry(), registry_team, member_id)
            )
        identity = await call("session_issue", {"principal_name": cli, "agent": cli}, config)
        session_id = identity.get("session")
        session_file = identity.get("file")
        if (
            not isinstance(session_id, str)
            or not SESSION_ID.fullmatch(session_id)
            or session_id.split("#", 1)[0] != cli
            or identity.get("principal") != cli
            or session_file != str(credential_path(config.data_dir, session_id))
        ):
            raise BridgeError("identity_unavailable", "Invalid KiraBridge session identity")
    claimed = None
    try:
        if session_id:
            claimed = _register_session(
                registry,
                {
                    "id": session_id,
                    "cli": cli,
                    "team_id": registry_team,
                    "member_id": member_id,
                    "owner": owner,
                    "bridge_session": session_id,
                    "state": "running",
                },
                claim,
            )
            _require_session_owner(claimed, session_id)

        # Inherit the app's normal user environment, removing any other session's identity.
        overrides = dict(getattr(adapter_for(cli), "launch_environment", {}))
        if cli == "opencode" and session_file and member_id:
            try:
                profile_id = UUID(str(member_id))
            except ValueError:
                profile_id = None
            if profile_id is not None:
                state_root = (
                    paths.application_data_dir("KirOS") / "opencode-state" / str(team)
                    if sys.platform == "darwin"
                    else directory / "opencode-state"
                )
                private_directory(state_root)
                isolated = state_root / str(profile_id)
                private_directory(isolated)
                overrides["XDG_STATE_HOME"] = str(isolated)
        if session_file:
            overrides[ENVIRONMENT] = session_file
            if cli == "opencode" and bridge:
                spec = {**bridge, "env": {ENVIRONMENT: session_file}}
                native = opencode_settings(profile, spec, full=False)
                if model:
                    native["model"] = model
                else:
                    native.pop("model", None)
                overrides["OPENCODE_CONFIG_CONTENT"] = json.dumps(native)
        control_socket = None
        if session_id and owner == "swift" and registry and hasattr(registry, "socket_path"):
            path = registry.socket_path(session_id)
            if isinstance(path, Path) and len(os.fsencode(path)) < 104:
                try:
                    private_directory(path.parent)
                except (BridgeError, OSError):
                    pass
                else:
                    control_socket = str(path)
        arguments = cli_arguments(cli, model, session_file, bridge)
        if chatgpt_login:
            arguments.extend(
                ("-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"')
            )
        if api_profile is not None:
            arguments.extend(("--api", api_profile))
        return {
            "executable": str(executable),
            "arguments": arguments,
            "directory": str(directory),
            "environment": overrides,
            "session": session_id,
            **({"control_socket": control_socket} if control_socket else {}),
            **(
                {"reservation": _reservation(claimed)}
                if owner == "swift" and claimed and claimed.get("state") == "starting"
                else {}
            ),
        }
    except Exception:
        if session_id:
            # A reserved KirOS Python launch owns cancellation, including uncertain
            # outcomes. Sending session_end here too could replay a timed-out call.
            context = getattr(registry, "launch_attempt", None) if owner == "python" else None
            attempt = context.get() if context is not None else None
            managed = isinstance(attempt, dict) and attempt.get("issued") == session_id
            if claimed is not None and claimed.get("id") != session_id:
                # KirOS 03db954 adopts the incumbent without cancelling this launch.
                # Consume the cleanup before awaiting so _cancel_start cannot retry
                # if the incumbent disappears during an uncertain release.
                if managed:
                    attempt["issuing"] = False
                await _release_identity(session_id, config, call=call)
            elif not managed:
                await end(session_id, config, call=call)
        raise


async def _release_identity(session, config, *, call):
    if not isinstance(session, str) or not SESSION_ID.fullmatch(session):
        raise BridgeError("identity_unavailable", "Invalid KiraBridge session identity")
    try:
        result = await call("session_end", {"session_id": session}, config)
    except TimeoutError as error:
        raise BridgeError("session_end_unconfirmed", "Session end timed out") from error
    if (
        not isinstance(result, dict)
        or result.get("error")
        or result.get("session") != session
        or result.get("ended") is not True
    ):
        raise BridgeError("session_end_unconfirmed", "Session end was not confirmed")
    return result


async def end(session, config, *, call=daemon):
    result = await _release_identity(session, config, call=call)
    _unregister_session(session)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    models = sub.add_parser("member-models")
    models.add_argument("cli", choices=CLI_KINDS)
    models.add_argument("--workspace-id", type=UUID)
    models.add_argument("--member-id", type=UUID)
    start = sub.add_parser("prepare")
    start.add_argument("cli", choices=CLI_KINDS)
    start.add_argument("team", type=UUID)
    start.add_argument("bundled_kiros")
    start.add_argument("--model")
    start.add_argument("--chatgpt-login", action="store_true")
    start.add_argument("--claude-subscription", action="store_true")
    start.add_argument("--team-id")
    start.add_argument("--member-id")
    start.add_argument("--owner", default="swift", choices=("swift", "python"))
    report = sub.add_parser("started")
    report.add_argument("team", type=UUID)
    report.add_argument("member", type=UUID)
    report.add_argument("session")
    report.add_argument("pid", type=int)
    report.add_argument("birth", type=int)
    report.add_argument("reservation")
    inbox = sub.add_parser("worker-inbox")
    inbox.add_argument("team_id")
    inbox.add_argument("session")
    claim = sub.add_parser("claim-worker-turn")
    claim.add_argument("team_id")
    claim.add_argument("session")
    claim.add_argument("message_id")
    claim.add_argument("nonce")
    close = sub.add_parser("end")
    close.add_argument("session")
    args = parser.parse_args(argv)
    try:
        if args.action == "started":
            result = report_start(
                args.team, args.member, args.session, args.pid, args.birth, args.reservation
            )
            print(json.dumps(result))
            return 0
        config = load_config()
        if args.action == "member-models":
            result = asyncio.run(
                member_models(
                    args.cli,
                    config,
                    workspace_id=args.workspace_id,
                    member_id=args.member_id,
                    native_catalog=True,
                )
            )
        elif args.action == "worker-inbox":
            result = asyncio.run(worker_inbox(config, args.team_id, args.session))
        elif args.action == "claim-worker-turn":
            result = asyncio.run(
                claim_worker_turn(config, args.team_id, args.session, args.message_id, args.nonce)
            )
        elif args.action == "prepare":
            result = asyncio.run(
                prepare(
                    args.cli,
                    args.model,
                    args.team,
                    args.bundled_kiros,
                    config,
                    team_id=args.team_id,
                    member_id=args.member_id,
                    owner=args.owner,
                    chatgpt_login=args.chatgpt_login,
                    claude_subscription=args.claude_subscription,
                )
            )
        else:
            result = asyncio.run(end(args.session, config))
    except BridgeError as error:
        print(json.dumps({"error": error.code}))
        return 2
    except TimeoutError:
        # A timed-out issue may have created an identity despite the missing receipt.
        print(json.dumps({"error": "identity_unavailable"}))
        return 2
    except (OSError, ValueError):
        print(json.dumps({"error": "profile_unavailable"}))
        return 2
    except Exception:
        print(json.dumps({"error": "identity_unavailable"}))
        return 2
    print(json.dumps(result, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
