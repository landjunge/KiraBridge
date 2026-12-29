"""OpenRouter's OpenAI-compatible text API with a closed free-model route."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

from kirabridge.agent_manager.openrouter_budget import BudgetDenied, TollGateOpenRouterDispatcher
from kirabridge.agent_manager.openrouter_credentials import (
    exact_local_credential,
    keychain_or_opencode_credential,
)
from kirabridge.agent_manager.qwen_mcp import task_server
from kirabridge.bridge_core.config import is_kiros_local, is_vault_reference
from kirabridge.bridge_core.models import BridgeError, UncertainExecution, digest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.model_router.credentials import (
    CredentialCheck,
    CredentialIdentity,
    CredentialStatus,
)
from kirabridge.openrouter_models import (
    OPENROUTER_CHAT_API,
    OPENROUTER_DEEPSEEK_MAX_PRICE,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_PAID_MODELS,
    OPENROUTER_TOOL_MODELS,
)
from kirabridge.terminal_manager import minimal_environment

_MAX_RESPONSE_BYTES = 1048576
_MAX_TOOL_CATALOG_BYTES = 65536
_FREE_RATE = Decimal("0")
_BEARER = re.compile(r"[A-Za-z0-9._~+/-]+=*")
_SCOPED_READ_QUERY_DESCRIPTION = (
    "Read or list files granted to this task. Pass query.operation as file.read or file.list "
    "and query.path as an absolute path inside the task's authorized roots. "
    "For file.read, max_bytes is at most 65536. Use the returned next_offset to page "
    "and expected_identity to pin the original file. This tool performs no writes."
)


def _credential(config) -> str:
    if config.openrouter_credential_source == "environment":
        key = os.environ.get(config.api_key_env)
        if key:
            return key
        raise BridgeError("agent_auth", "OpenRouter credential is unavailable")
    if config.openrouter_credential_source == "macos_keychain":
        return keychain_or_opencode_credential()
    raise BridgeError("agent_auth", "OpenRouter credential source is unsupported")


@dataclass(frozen=True)
class ScopedCredentials:
    """Authority injected by the trusted caller, independent of AgentInput."""

    identity_for: Callable[[dict], CredentialIdentity | None]
    status: CredentialCheck
    material: Callable[[str, str, str, CredentialIdentity], Awaitable[str | None]] | None = None

    probe_local_availability: bool = False

    async def prepare(self, task, routes, identity):
        if not self.probe_local_availability:
            return self
        availability = {}
        for model, route in routes.items():
            for source in route.sources:
                reference = source.reference
                status = self.status(reference, "openrouter", model, identity)
                if status is CredentialStatus.AVAILABLE:
                    try:
                        key = await self.material(reference, "openrouter", model, identity)
                    except BridgeError:
                        key = None
                    status = (
                        CredentialStatus.AVAILABLE
                        if isinstance(key, str) and len(key) <= 4096 and _BEARER.fullmatch(key)
                        else CredentialStatus.UNAVAILABLE
                    )
                availability[reference, model] = status

        def status(reference, provider, model, caller):
            current = self.status(reference, provider, model, caller)
            if self.identity_for(task) != identity or caller != identity:
                return CredentialStatus.DENIED
            if current is not CredentialStatus.AVAILABLE:
                return current
            return availability.get((reference, model), CredentialStatus.DENIED)

        return ScopedCredentials(self.identity_for, status, self.material)

    async def key_for(self, task, reference, model, identity):
        def authorized():
            return (
                self.identity_for(task) == identity
                and self.status(reference, "openrouter", model, identity)
                is CredentialStatus.AVAILABLE
            )

        try:
            if not is_vault_reference(reference) and authorized():
                key = (
                    await self.material(reference, "openrouter", model, identity)
                    if self.material is not None
                    else await asyncio.to_thread(exact_local_credential, reference)
                )
                if (
                    isinstance(key, str)
                    and len(key) <= 4096
                    and _BEARER.fullmatch(key)
                    and authorized()
                ):
                    return key
        except Exception:
            pass
        raise BridgeError(
            "credential_scope_unconfirmed", "OpenRouter credential is no longer authorized"
        ) from None


def bridge_scoped_credentials(config, store, security):
    from kirabridge.session_identity import reporter_identity

    def identity_for(task):
        agent, principal = task.get("agent"), task["principal"]
        if not agent or agent not in security.principal(principal, "agent.execute").agents:
            return None
        row = store.db.execute(
            "SELECT session_id FROM task_credential_sessions WHERE task_id=?", (task["id"],)
        ).fetchone()
        if row and reporter_identity(store, principal, row[0]):
            return CredentialIdentity(agent, row[0])
        return None

    def status(reference, provider, model, identity):
        agent = config.agents.get(identity.agent_id)
        routes = agent.openrouter_credential_routes if agent else None
        route = routes.get(model) if routes else None
        if (
            provider == "openrouter"
            and not is_kiros_local(reference)
            and route
            and any(source.reference == reference for source in route.sources)
        ):
            return CredentialStatus.AVAILABLE
        return CredentialStatus.DENIED

    async def material(reference, provider, model, identity):
        return await asyncio.to_thread(exact_local_credential, reference)

    return ScopedCredentials(identity_for, status, material, probe_local_availability=True)


async def _bounded_body(response: httpx.Response, limit: int) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=8192):
        body.extend(chunk)
        if len(body) > limit:
            raise UncertainExecution("provider_protocol", "OpenRouter response exceeded its limit")
    return bytes(body)


def _decimal_price(value) -> Decimal:
    try:
        price = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise BridgeError("provider_metadata", "OpenRouter pricing metadata is invalid") from None
    if not price.is_finite() or price < 0:
        raise BridgeError("provider_metadata", "OpenRouter pricing metadata is invalid")
    return price


def tool_guide(task, args, tool_names) -> str:
    """How this task's scoped tools are called: the model cannot guess cwd or task ID.

    The task proxy still enforces every rule (paths inside cwd, child of this task,
    granted operations); this text only names them so valid calls are possible.
    """
    task_id = task.get("id") if isinstance(task, dict) else None
    granted = [
        op
        for op in ("file.read", "file.list", "file.write", "file.mkdir")
        if op in args.mcp_operations
    ]
    lines = [
        "You can work with files through KiraBridge tools.",
        f"Working directory: {args.cwd}. Use absolute paths inside it only.",
    ]
    if "read_query" in tool_names and {"file.read", "file.list"} & set(granted):
        lines.append(
            'Read or list with read_query: {"query": {"operation": "file.read" or '
            '"file.list", "path": "<absolute path>"}}.'
        )
    if "task_request" in tool_names and task_id and granted:
        shapes = {
            "file.read": 'file.read {"path": "<absolute path>"}',
            "file.list": 'file.list {"path": "<absolute dir>"}',
            "file.write": 'file.write {"path": "<absolute path>", "text": "<content>",'
            ' "overwrite": false}',
            "file.mkdir": 'file.mkdir {"path": "<absolute dir>"}',
        }
        lines.append(
            "Run one file operation ("
            + ", ".join(granted)
            + ') with task_request: {"request": {"task_id": "<new id, letters/digits/_/->",'
            ' "idempotency_key": "<same id>", "parent_id": "'
            + task_id
            + '", "operation": "<operation>", "arguments": {...}}}. Arguments: '
            + "; ".join(shapes[op] for op in granted)
            + "."
        )
        if "task_get" in tool_names:
            lines.append('Read its outcome and content with task_get {"task_id": "<that id>"}.')
        lines.append("Never send a request again under a new id after an unclear outcome.")
    return "\n".join(lines)


def _paid_prices(catalog: dict, model: str) -> tuple[Decimal, Decimal]:
    if not isinstance(catalog, dict):
        raise BridgeError("provider_metadata", "TollGate model pricing is unavailable")
    sync = catalog.get("sync")
    revision = catalog.get("catalog_revision")
    models = catalog.get("models")
    if (
        catalog.get("status") != "available"
        or catalog.get("source") != "tollgate"
        or catalog.get("provider") != "openrouter"
        or not isinstance(sync, dict)
        or sync.get("synced") is not True
        or sync.get("stale_warning") is not False
        or not isinstance(revision, dict)
        or type(revision.get("revision")) is not int
        or revision["revision"] <= 0
        or not isinstance(models, list)
    ):
        raise BridgeError("provider_metadata", "TollGate model pricing is unavailable or stale")
    matches = [
        item
        for item in models
        if isinstance(item, dict)
        and item.get("provider") == "openrouter"
        and item.get("model") == model
    ]
    if len(matches) != 1:
        raise BridgeError(
            "provider_metadata", "TollGate did not confirm one current record for this model"
        )
    row = matches[0]
    prices = row.get("prices")
    if not isinstance(prices, list):
        raise BridgeError("provider_metadata", "TollGate model pricing is unavailable")

    rates = {}
    for component in ("input", "output"):
        entries = [
            item for item in prices if isinstance(item, dict) and item.get("component") == component
        ]
        if not entries:
            raise BridgeError("provider_metadata", "TollGate model pricing is incomplete")
        amounts = []
        for item in entries:
            if (
                item.get("currency") != "USD"
                or item.get("unit") != "1M_tokens"
                or item.get("status") != "official"
                or item.get("amount") is None
            ):
                raise BridgeError("provider_metadata", "TollGate model pricing is not certain")
            amounts.append(_decimal_price(item["amount"]))
        rates[component] = max(amounts) / Decimal(1000000)
    return rates["input"], rates["output"]


class OpenRouterAdapter:
    """Bounded text/tool turns through KiraBridge's task-scoped stdio MCP proxy."""

    interface_version = "1"

    def __init__(
        self,
        bridge_config=None,
        *,
        client_factory=None,
        pool_factory=None,
        model_catalog_reader=None,
        scoped_credentials: ScopedCredentials | None = None,
        paid_dispatcher=None,
    ):
        self.bridge_config = bridge_config
        self.client_factory = client_factory or httpx.AsyncClient
        self.pool_factory = pool_factory or MCPClientPool
        self.model_catalog_reader = model_catalog_reader
        self.scoped_credentials = scoped_credentials
        self.paid_dispatcher = paid_dispatcher
        self.budget_pauses = {}

    def resume_budget_pause(self, task_id: str, pause_id: str) -> dict:
        pause = self.budget_pauses.get(task_id)
        if pause is None or pause[0] != pause_id or pause[1].done():
            raise BridgeError(
                "budget_pause_unavailable", "This budget pause is no longer available"
            )
        pause[1].set_result(None)
        return {"id": task_id, "resumed": True}

    async def _wait_for_budget_resume(self, task_id, evidence, progress):
        pause_id = uuid.uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.budget_pauses[task_id] = (pause_id, future)
        try:
            await progress({**evidence, "event": "tollgate_budget_paused", "pause_id": pause_id})
            await future
        finally:
            self.budget_pauses.pop(task_id, None)
        await progress({**evidence, "event": "provider_request_prepared"})

    async def execute(self, task, args, config, roots, running, progress) -> dict:
        try:
            async with asyncio.timeout(args.timeout):
                return await self._execute_bounded(task, args, config, roots, running, progress)
        except TimeoutError:
            raise UncertainExecution(
                "provider_timeout", "OpenRouter task deadline elapsed"
            ) from None

    async def _execute_bounded(self, task, args, config, roots, running, progress) -> dict:
        model = args.model or config.model
        # Paid execution is disabled unless an exact, real TollGate ledger dispatcher and
        # explicit credential route were supplied. Main still has no implicit paid dispatcher.
        if model in OPENROUTER_PAID_MODELS and config.openrouter_allow_paid:
            if (
                not isinstance(self.paid_dispatcher, TollGateOpenRouterDispatcher)
                or config.openrouter_credential_routes is None
            ):
                raise BridgeError("tollgate_required", "Paid OpenRouter turns are not enabled")
            from kirabridge.agent_manager.tollgate_gate import require_paid_contract

            try:
                require_paid_contract(self.paid_dispatcher.settings)
            except Exception:
                raise BridgeError(
                    "tollgate_required", "TollGate paid contract unavailable"
                ) from None
        has_tool_scope = bool(args.mcp_grants or args.mcp_operations or args.mcp_read_roots)
        model_catalog_revision = None
        paid_catalog = None
        get_key = None
        selected_reference = None
        identity = None
        if config.openrouter_credential_routes is not None:
            from kirabridge.model_router import FIXED, OPENROUTER, ModelRouter, RouteRequest
            from kirabridge.model_router.preview import auto_connector

            access = self.scoped_credentials
            try:
                identity = access.identity_for(task) if access is not None else None
            except Exception:
                identity = None
            if not isinstance(identity, CredentialIdentity):
                raise BridgeError(
                    "credential_scope_unconfirmed",
                    "OpenRouter needs an authenticated agent and session for credential routes",
                )
            if self.model_catalog_reader is None:
                raise BridgeError("provider_metadata", "No verified OpenRouter catalogue available")
            auto = args.model is None and config.openrouter_auto_free
            named_paid = not auto and model not in OPENROUTER_FREE_MODELS
            if named_paid and (not config.openrouter_allow_paid or self.paid_dispatcher is None):
                raise BridgeError(
                    "tollgate_required", "Paid credential routes need an account-scoped budget"
                )
            routes = config.openrouter_credential_routes
            if not auto:
                routes = {model: routes[model]} if model in routes else {}
            access = await access.prepare(task, routes, identity)
            connector = (
                auto_connector(config, has_tool_scope)
                if auto
                else OPENROUTER.with_models((), allow_paid=named_paid)
            )
            router = ModelRouter(
                {"openrouter": connector},
                self.model_catalog_reader,
                credential_routes={("openrouter", name): route for name, route in routes.items()},
                credential_status=access.status,
            )
            request = RouteRequest(
                **({} if auto else {"mode": FIXED, "pinned": ("openrouter", model)}),
                need=("text", "tools") if has_tool_scope else ("text",),
                credential_identity=identity,
                allow_paid=named_paid,
            )
            if named_paid:
                paid_catalog = await self.model_catalog_reader.read_provider("openrouter", [model])
                decision = router.preview_catalog(request, paid_catalog)
            else:
                decision = await router.route(request)
            if not decision.selected or decision.selected["free"] is named_paid:
                raise BridgeError(
                    "credential_route_unavailable",
                    "No authorized OpenRouter route is available",
                )
            model = decision.selected["model"]
            selected_reference = decision.selected["credential_ref"]
            if named_paid and is_kiros_local(selected_reference):
                raise BridgeError(
                    "tollgate_required", "No paid local-account binding in this ledger"
                )
            model_catalog_revision = decision.sources["openrouter"]["catalog_revision"]

            async def get_key():
                return await access.key_for(task, selected_reference, model, identity)

        elif is_kiros_local(config.openrouter_credential_source):
            from kirabridge.model_router import FIXED, OPENROUTER, ModelRouter, RouteRequest

            if (
                task.get("principal") not in {"local", "kiros"}
                or model != config.model
                or self.model_catalog_reader is None
            ):
                raise BridgeError("credential_scope_unconfirmed", "Local API profile mismatch")
            router = ModelRouter({"openrouter": OPENROUTER}, self.model_catalog_reader)
            decision = await router.route(
                RouteRequest(
                    mode=FIXED,
                    pinned=("openrouter", model),
                    need=("text", "tools") if has_tool_scope else ("text",),
                )
            )
            if not decision.selected or decision.selected["free"] is not True:
                raise BridgeError(
                    "no_free_provider", "Local profile requires a verified free route"
                )
            model_catalog_revision = decision.sources["openrouter"]["catalog_revision"]

            async def get_key():
                key = await asyncio.to_thread(
                    exact_local_credential, config.openrouter_credential_source
                )
                if not isinstance(key, str) or not _BEARER.fullmatch(key):
                    raise BridgeError("agent_auth", "Local KirOS account unavailable")
                return key

        elif args.model is None and config.openrouter_auto_free:
            from kirabridge.model_router import ModelRouter, RouteRequest
            from kirabridge.model_router.preview import auto_connector

            connector = auto_connector(config, has_tool_scope)
            if self.model_catalog_reader is None:
                raise BridgeError("no_free_provider", "No verified free catalogue available")
            router = ModelRouter({"openrouter": connector}, self.model_catalog_reader)
            request = RouteRequest(need=("text", "tools") if has_tool_scope else ("text",))
            decision = await router.route(request)
            if not decision.selected:
                raise BridgeError("no_free_provider", "No verified free model available")
            model = decision.selected["model"]
            model_catalog_revision = decision.sources["openrouter"]["catalog_revision"]

        is_free = model in OPENROUTER_FREE_MODELS
        if not is_free and model not in OPENROUTER_PAID_MODELS:
            raise BridgeError(
                "provider_paid_disabled", "OpenRouter model is not explicitly enabled"
            )
        if has_tool_scope and model not in OPENROUTER_TOOL_MODELS:
            raise BridgeError("agent_tools_denied", "Selected model is not approved for tool calls")
        output_limit = config.openrouter_max_output_tokens
        input_limit = config.openrouter_max_prompt_bytes
        input_rate = output_rate = None
        if not is_free:
            if not config.openrouter_allow_paid:
                raise BridgeError("provider_paid_disabled", "Paid OpenRouter models are disabled")
            input_limit = config.openrouter_paid_max_prompt_bytes
            output_limit = config.openrouter_paid_max_output_tokens
            if (
                input_limit is None
                or output_limit is None
                or config.openrouter_paid_max_cost_usd is None
            ):
                raise BridgeError(
                    "agent_config", "Paid OpenRouter requests require explicit limits"
                )
            if self.model_catalog_reader is None:
                raise BridgeError("provider_metadata", "TollGate model catalogue is not configured")
            catalog = paid_catalog
            if catalog is None:
                catalog = await self.model_catalog_reader.read_openrouter([model])
            input_rate, output_rate = _paid_prices(catalog, model)
            model_catalog_revision = catalog.get("catalog_revision")

        prompt_bytes = len(args.prompt.encode("utf-8"))
        if prompt_bytes > input_limit:
            raise BridgeError(
                "provider_input_limit", "OpenRouter prompt exceeds the configured limit"
            )

        timeout = httpx.Timeout(args.timeout)
        try:
            async with self.client_factory(timeout=timeout, trust_env=False) as client:
                if not is_free:
                    # A UTF-8 byte is a conservative upper bound for a text token;
                    # reserve framing overhead, and budget the full completion cap.
                    # The catalog prices one token; the approved ceiling is per 1M tokens.
                    ceiling = OPENROUTER_DEEPSEEK_MAX_PRICE
                    million = Decimal(1000000)
                    if input_rate * million > Decimal(
                        str(ceiling["prompt"])
                    ) or output_rate * million > Decimal(str(ceiling["completion"])):
                        raise BridgeError(
                            "provider_paid_budget", "DeepSeek price exceeds the approved ceiling"
                        )
                tool_context = None
                if has_tool_scope:
                    if self.bridge_config is None or not config.openrouter_mcp_tools:
                        raise BridgeError(
                            "agent_tools_denied", "OpenRouter MCP profile is not configured"
                        )
                    tool_context = task_server(
                        self.bridge_config,
                        task,
                        args,
                        args.timeout,
                        operator_tools=config.openrouter_mcp_tools,
                        operator_operations=config.openrouter_mcp_operations,
                        operator_read_roots=config.openrouter_mcp_read_roots,
                        max_calls=config.openrouter_max_tool_calls,
                        prefix="openrouter",
                    )
                if tool_context is None:
                    return await self._conversation(
                        client,
                        task,
                        args,
                        config,
                        model,
                        is_free,
                        input_limit,
                        output_limit,
                        input_rate,
                        output_rate,
                        None,
                        running,
                        progress,
                        model_catalog_revision=model_catalog_revision,
                        get_key=get_key,
                        selected_reference=selected_reference,
                        credential_identity=identity,
                    )
                with tool_context as spec:
                    return await self._conversation(
                        client,
                        task,
                        args,
                        config,
                        model,
                        is_free,
                        input_limit,
                        output_limit,
                        input_rate,
                        output_rate,
                        spec,
                        running,
                        progress,
                        model_catalog_revision=model_catalog_revision,
                        get_key=get_key,
                        selected_reference=selected_reference,
                        credential_identity=identity,
                    )
        except (httpx.HTTPError, OSError):
            raise UncertainExecution(
                "provider_disconnected", "OpenRouter response cannot be confirmed"
            ) from None

    async def _conversation(
        self,
        client,
        task,
        args,
        config,
        model,
        is_free,
        input_limit,
        output_limit,
        input_rate,
        output_rate,
        server_spec,
        running,
        progress,
        *,
        model_catalog_revision=None,
        get_key=None,
        selected_reference=None,
        credential_identity=None,
    ):
        pool = peer_id = None
        tool_catalog = []
        if server_spec is not None:
            pool, peer_id, tool_catalog = await self._connect_task_proxy(server_spec, args, config)
        messages = [{"role": "user", "content": args.prompt}]
        if tool_catalog:
            names = {getattr(tool, "name", None) for tool in tool_catalog}
            messages.insert(0, {"role": "system", "content": tool_guide(task, args, names)})
        models = [model]
        million = Decimal(1_000_000)
        max_price = (
            {"prompt": 0, "completion": 0}
            if is_free
            else {"prompt": float(input_rate * million), "completion": float(output_rate * million)}
        )
        request_count = tool_call_count = 0
        spent_bound = Decimal(0)
        reported_cost_total = Decimal(0)
        reported_cost_known = False
        final_text = ""
        final_result = None
        choice = None
        try:
            for turn in range(config.openrouter_max_turns):
                definitions = self._openai_tools(tool_catalog)
                request_bytes = len(
                    json.dumps(
                        {"messages": messages, "tools": definitions},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ).encode()
                )
                if request_bytes > input_limit:
                    raise BridgeError(
                        "provider_input_limit", "OpenRouter context exceeds its limit"
                    )
                if not is_free:
                    turn_bound = (
                        Decimal(request_bytes + 64) * Decimal(str(max_price["prompt"]))
                        + Decimal(output_limit) * Decimal(str(max_price["completion"]))
                    ) / million
                    if spent_bound + turn_bound > config.openrouter_paid_max_cost_usd:
                        raise BridgeError(
                            "provider_paid_budget", "OpenRouter task exceeds its cost limit"
                        )
                    spent_bound += turn_bound
                body = {
                    "models": models,
                    "messages": messages,
                    "max_tokens": output_limit,
                    "stream": False,
                }
                if definitions:
                    body.update(tools=definitions, tool_choice="auto", parallel_tool_calls=False)
                body["usage"] = {"include": True}
                body["provider"] = {
                    "allow_fallbacks": False,
                    "max_price": max_price,
                }
                if not is_free and (
                    not isinstance(self.paid_dispatcher, TollGateOpenRouterDispatcher)
                    or credential_identity is None
                    or selected_reference is None
                ):
                    raise BridgeError(
                        "tollgate_required", "Paid OpenRouter calls require a TollGate reservation"
                    )
                request_count += 1
                request_evidence = {
                    "agent": args.agent,
                    "adapter": "openrouter_api",
                    "model": model,
                    "event": "provider_request_prepared",
                    "provider_request_count": request_count,
                }
                prepared_hash = digest(body)
                options = {}
                prepare = getattr(self, "prepare_protected", None)
                if is_free and is_vault_reference(selected_reference) and prepare:
                    grant = self.paid_dispatcher.grant_for(task, model)
                    if grant is None or grant.credential_ref != selected_reference:
                        raise BridgeError(
                            "credential_scope_unconfirmed", "Protected access unavailable"
                        )
                    options["prepared"] = await prepare(
                        task, credential_identity, grant, body, turn
                    )
                await (running if request_count == 1 else progress)(request_evidence)

                async def protected(
                    grant,
                    attempt_id,
                    *,
                    body=body,
                    turn=turn,
                    request_hash=prepared_hash,
                    options=options,
                    evidence=request_evidence,
                ):
                    if grant is None or grant.credential_ref != selected_reference:
                        raise BridgeError(
                            "credential_scope_unconfirmed", "Protected access unavailable"
                        )
                    await progress({**evidence, "event": "provider_request_attempted"})
                    return await self.protected_send(
                        task,
                        credential_identity,
                        grant,
                        body,
                        turn,
                        attempt_id,
                        request_hash,
                        **options,
                    )

                if is_free and is_vault_reference(selected_reference):
                    raw = await protected(
                        self.paid_dispatcher.grant_for(task, model),
                        digest({"task": task["id"], "turn": turn}),
                    )
                elif is_free:
                    raw = await self._post_chat(
                        client, body, config, progress, request_evidence, get_key=get_key
                    )
                else:

                    async def send(
                        credential_ref,
                        *,
                        grant=None,
                        attempt_id=None,
                        protected=protected,
                        body=body,
                        evidence=request_evidence,
                    ):
                        expected = selected_reference
                        if (
                            expected is None
                            and config.openrouter_credential_source == "environment"
                        ):
                            expected = "env:" + config.api_key_env
                        if credential_ref != expected:
                            raise BridgeError(
                                "tollgate_required",
                                "Paid OpenRouter access differs from reservation",
                            )
                        if is_vault_reference(credential_ref):
                            return await protected(grant, attempt_id)
                        return await self._post_chat(
                            client, body, config, progress, evidence, get_key=get_key
                        )

                    dispatch_args = {
                        "task": task,
                        "model": model,
                        "turn": turn,
                        "quote_usd": turn_bound,
                        "request_hash": digest(body),
                        "credential_identity": credential_identity,
                        "selected_reference": selected_reference,
                        "send": send,
                    }
                    while True:
                        try:
                            raw = await self.paid_dispatcher(**dispatch_args)
                            break
                        except BudgetDenied as denial:
                            if (
                                not denial.resumable
                                or not args.pause_on_budget
                                or credential_identity is None
                            ):
                                raise
                            await self._wait_for_budget_resume(
                                task["id"], request_evidence, progress
                            )
                            dispatch_args["resume_after"] = denial
                final_result, choice, message = self._parse_completion(raw)
                if final_result.get("model") != model:
                    # An upstream call may have happened. Never dispatch tools or retry.
                    raise UncertainExecution(
                        "provider_model_unconfirmed",
                        "OpenRouter did not confirm the exact requested model",
                    )
                usage = final_result.get("usage")
                if isinstance(usage, dict):
                    call_cost = self._reported_cost(usage)
                    if call_cost is not None:
                        if is_free and Decimal(call_cost) != 0:
                            raise UncertainExecution(
                                "provider_free_price_mismatch",
                                "OpenRouter reported a charge for the zero-price route",
                            )
                        reported_cost_total += Decimal(call_cost)
                        reported_cost_known = True
                final_text = message.get("content") or ""
                calls = message.get("tool_calls") or []
                if choice["finish_reason"] != "tool_calls":
                    if calls:
                        raise UncertainExecution(
                            "provider_protocol", "OpenRouter tool response was malformed"
                        )
                    break
                if not isinstance(calls, list) or not calls or pool is None:
                    raise BridgeError("agent_tools_denied", "OpenRouter requested ungranted tools")
                if turn + 1 >= config.openrouter_max_turns:
                    raise BridgeError(
                        "provider_tool_turn_budget", "OpenRouter tool turn budget is exhausted"
                    )
                if tool_call_count + len(calls) > config.openrouter_max_tool_calls:
                    raise BridgeError(
                        "provider_tool_call_budget", "OpenRouter tool call budget is exhausted"
                    )
                normalized = self._validate_tool_calls(calls, tool_catalog)
                messages.append(
                    {
                        "role": "assistant",
                        "content": message.get("content"),
                        "tool_calls": [
                            {
                                "id": item["id"],
                                "type": "function",
                                "function": {
                                    "name": item["function"]["name"],
                                    "arguments": json.dumps(
                                        item["function"]["arguments"],
                                        ensure_ascii=False,
                                        separators=(",", ":"),
                                    ),
                                },
                            }
                            for item in normalized
                        ],
                    }
                )
                for item in normalized:
                    function = item["function"]
                    tool_call_count += 1
                    await progress(
                        {
                            "agent": args.agent,
                            "adapter": "openrouter_api",
                            "event": "mcp_tool_dispatch",
                            "tool": function["name"],
                            "tool_call_count": tool_call_count,
                        }
                    )
                    # The stdio proxy rechecks task owner/args/permissions and consumes
                    # its one-shot call budget before dispatch. Never replay exceptions.
                    result = await pool.call(
                        peer_id, function["name"], function["arguments"], task_id=task.get("id")
                    )
                    if result.isError:
                        raise BridgeError(
                            "agent_tool_rejected", "Task-scoped MCP tool returned an error"
                        )
                    content = self._serialize_tool_result(
                        result, config.openrouter_max_tool_result_bytes
                    )
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": item["id"],
                            "content": content,
                        }
                    )
            else:
                raise BridgeError("provider_tool_turn_budget", "OpenRouter turn budget exhausted")
        finally:
            if pool is not None:
                await pool.disconnect(peer_id)
        if final_result is None:
            raise UncertainExecution("provider_protocol", "OpenRouter returned no completion")
        usage = final_result.get("usage") if isinstance(final_result.get("usage"), dict) else {}
        evidence = {
            "agent": args.agent,
            "adapter": "openrouter_api",
            "requested_models": models,
            "selected_model": self._bounded_string(final_result.get("model"), 256),
            "request_id": self._bounded_string(final_result.get("id"), 256),
            "finish_reason": choice["finish_reason"],
            "provider_request_count": request_count,
            "tool_call_count": tool_call_count,
            "prompt_tokens": self._token_count(usage.get("prompt_tokens")),
            "completion_tokens": self._token_count(usage.get("completion_tokens")),
            "paid_cost_upper_bound_usd": str(spent_bound) if not is_free else None,
            "tollgate_catalog_revision": model_catalog_revision,
            "reported_cost_usd": str(reported_cost_total) if reported_cost_known else None,
            "tools_enabled": bool(tool_catalog),
        }
        return {
            "success": choice["finish_reason"] == "stop",
            "text": final_text,
            "evidence": evidence,
            "scope": "agent_turn",
            "project_completion_verified": False,
        }

    async def _connect_task_proxy(self, server_spec, args, config):
        peer_id = "kirabridge-openrouter-task"
        env = minimal_environment()
        env["HOME"] = str(Path.home())
        env.update({item["name"]: item["value"] for item in server_spec.get("env", [])})
        pool = self.pool_factory(
            max_connections=1,
            call_timeout=min(args.timeout, 30),
            max_catalog_bytes=_MAX_TOOL_CATALOG_BYTES,
        )
        peer = Peer(
            id=peer_id,
            command=server_spec["command"],
            args=tuple(server_spec["args"]),
            env=env,
            cwd=args.cwd,
        )
        try:
            await pool.connect(peer)
            tools = await pool.list_tools(peer_id)
        except BaseException:
            await pool.disconnect(peer_id)
            raise
        if any(tool.name not in set(config.openrouter_mcp_tools) for tool in tools):
            await pool.disconnect(peer_id)
            raise BridgeError("agent_tools_denied", "MCP proxy exposed an unapproved tool")
        if len(tools) > 16:
            await pool.disconnect(peer_id)
            raise BridgeError("agent_tools_denied", "MCP tool catalog exceeds its bound")
        return pool, peer_id, tools

    @staticmethod
    def _openai_tools(catalog):
        definitions = []
        total = 0
        for tool in catalog:
            name = getattr(tool, "name", None)
            description = getattr(tool, "description", "") or ""
            schema = getattr(tool, "inputSchema", None)
            if (
                not isinstance(name, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
                or not isinstance(schema, dict)
                or not isinstance(description, str)
            ):
                raise BridgeError("agent_tools_denied", "MCP tool schema is invalid")
            # The task proxy exposes only scoped file reads through this built-in tool.
            if name == "read_query":
                description = _SCOPED_READ_QUERY_DESCRIPTION
            if len(description.encode()) > 2048:
                raise BridgeError("agent_tools_denied", "MCP tool schema is invalid")
            schema_bytes = len(
                json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode()
            )
            total += schema_bytes + len(description.encode()) + len(name)
            if schema_bytes > 16384 or total > _MAX_TOOL_CATALOG_BYTES:
                raise BridgeError("agent_tools_denied", "MCP tool catalog exceeds its byte budget")
            definitions.append(
                {
                    "type": "function",
                    "function": {"name": name, "description": description, "parameters": schema},
                }
            )
        return definitions

    @staticmethod
    def _validate_tool_calls(calls, catalog):
        allowed = {tool.name for tool in catalog}
        validated, seen = [], set()
        for call in calls:
            function = call.get("function") if isinstance(call, dict) else None
            call_id = call.get("id") if isinstance(call, dict) else None
            raw_args = function.get("arguments") if isinstance(function, dict) else None
            name = function.get("name") if isinstance(function, dict) else None
            if (
                not isinstance(call, dict)
                or call.get("type") != "function"
                or not isinstance(call_id, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", call_id)
                or call_id in seen
                or name not in allowed
                or not isinstance(raw_args, str)
                or len(raw_args.encode()) > 32768
            ):
                raise UncertainExecution("provider_protocol", "OpenRouter tool call is malformed")
            seen.add(call_id)
            try:
                arguments = json.loads(
                    raw_args,
                    parse_constant=lambda _: (_ for _ in ()).throw(ValueError()),
                )
            except (json.JSONDecodeError, ValueError):
                raise UncertainExecution(
                    "provider_protocol", "OpenRouter tool arguments are malformed"
                ) from None
            if not isinstance(arguments, dict):
                raise UncertainExecution(
                    "provider_protocol", "OpenRouter tool arguments must be an object"
                )
            validated.append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
        return validated

    @staticmethod
    def _serialize_tool_result(result, max_bytes):
        value = result.structuredContent
        if value is None:
            value = [
                {"type": getattr(item, "type", "text"), "text": getattr(item, "text", "")}
                for item in result.content
            ]
        try:
            content = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError):
            raise BridgeError(
                "provider_tool_result", "MCP tool result is not serializable"
            ) from None
        if len(content.encode()) > max_bytes:
            raise BridgeError("provider_tool_result", "MCP tool result exceeds its byte limit")
        return content

    @staticmethod
    def _parse_completion(raw):
        try:
            result = json.loads(raw)
            if not isinstance(result, dict):
                raise ValueError("completion must be an object")
            choices = result.get("choices")
            choice = choices[0] if isinstance(choices, list) and choices else None
            message = choice.get("message") if isinstance(choice, dict) else None
            finish = choice.get("finish_reason") if isinstance(choice, dict) else None
            if (
                not isinstance(message, dict)
                or finish not in {"stop", "tool_calls", "length"}
                or (
                    message.get("content") is not None
                    and not isinstance(message.get("content"), str)
                )
            ):
                raise ValueError("completion missing")
            return result, choice, message
        except (json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError, IndexError):
            raise UncertainExecution(
                "provider_protocol", "OpenRouter completion could not be confirmed"
            ) from None

    @staticmethod
    def _reported_cost(usage):
        if "cost" not in usage:
            return None
        try:
            value = Decimal(str(usage["cost"]))
            return str(value) if value.is_finite() and value >= 0 else None
        except (InvalidOperation, TypeError, ValueError):
            return None

    @staticmethod
    def _token_count(value):
        return value if type(value) is int and value >= 0 else None

    @staticmethod
    def _bounded_string(value, limit):
        return value[:limit] if isinstance(value, str) else None

    async def _post_chat(self, client, body, config, progress, evidence, *, get_key=None):
        key = await get_key() if get_key else _credential(config)
        if get_key and key in json.dumps(body, ensure_ascii=False):
            raise BridgeError("agent_auth", "OpenRouter credential appears in the request body")
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        try:
            await progress({**evidence, "event": "provider_request_attempted"})
            async with client.stream(
                "POST", OPENROUTER_CHAT_API, headers=headers, json=body
            ) as response:
                if response.status_code != 200:
                    status = response.status_code
                    error = (
                        UncertainExecution(
                            "provider_unknown", "OpenRouter request outcome is unknown"
                        )
                        if status >= 500 or status == 408
                        else BridgeError("provider_rejected", "OpenRouter rejected the request")
                    )
                    error.provider_error = {
                        "provider": "openrouter",
                        "source": "provider_http_status",
                        "http_status": status,
                        "category": {
                            401: "authentication",
                            403: "authentication",
                            402: "payment",
                            429: "rate_limit",
                        }.get(status, "provider"),
                    }
                    raise error
                await progress({**evidence, "event": "provider_request_accepted"})
                raw = await _bounded_body(response, _MAX_RESPONSE_BYTES)
                if get_key:
                    try:
                        contains_credential = key in json.dumps(json.loads(raw), ensure_ascii=False)
                    except (ValueError, RecursionError):
                        contains_credential = False
                    if contains_credential:
                        raise UncertainExecution(
                            "provider_protocol", "OpenRouter returned unsafe response data"
                        )
                return raw
        finally:
            headers.clear()
