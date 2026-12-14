"""One fixed Groq text completion. No provider switching or tool execution."""

from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path

import httpx

from kirabridge.agent_manager.tollgate_gate import load_pinned_tollgate
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.model_router import FIXED, GROQ, ModelRouter, RouteRequest


def _resolve(settings):
    package = load_pinned_tollgate(settings)
    from tollgate.accounting import credentials

    if Path(credentials.__file__).resolve().parents[1] != Path(package.__file__).resolve().parent:
        return None
    return credentials.value(GROQ.credential_ref)


class GroqAdapter:
    interface_version = "1"

    def __init__(self, settings, catalog, *, transport=None):
        self.settings = settings
        self.catalog = catalog
        self.transport = transport

    async def execute(self, task, args, config, roots, running, progress, *, budget_note=None):
        if (
            not budget_note
            or budget_note.get("decision") != "allow"
            or budget_note.get("plan_exhausted")
        ):
            raise BridgeError("tollgate_required", "Groq requires explicit TollGate approval")
        model = config.model
        if not model or args.model not in (None, model):
            raise BridgeError(
                "agent_model_unsupported", "Groq model differs from its fixed profile"
            )
        if (
            args.local_tools
            or args.mcp_grants
            or args.mcp_operations
            or args.mcp_read_roots
            or args.resume_session
        ):
            raise BridgeError("agent_tools_denied", "Groq accepts a single text turn only")
        size = len(args.prompt.encode())
        if size > config.groq_max_prompt_bytes:
            raise BridgeError("provider_input_limit", "Groq prompt exceeds its byte limit")

        connector = GROQ.with_models([model], allow_paid=config.groq_allow_paid)
        request = RouteRequest(
            mode=FIXED,
            pinned=("groq", model),
            allow_paid=args.model == model,
            min_context=size + 64 + config.groq_max_output_tokens,
        )
        catalog = await self.catalog.read_provider("groq", [model])
        if catalog.get("source") != "tollgate":
            raise BridgeError("provider_metadata", "Expected a TollGate catalogue")
        decision = ModelRouter({"groq": connector}, self.catalog).preview_catalog(request, catalog)
        route = decision.selected
        if not route:
            raise BridgeError(
                "provider_metadata", "Groq fixed route rejected: " + decision.rejected[0]["reason"]
            )
        row = next(item for item in catalog["models"] if item["model"] == model)
        limit = row.get("max_output_tokens")
        if limit is not None and (type(limit) is not int or config.groq_max_output_tokens > limit):
            raise BridgeError(
                "provider_output_limit", "Groq completion exceeds the catalogue limit"
            )
        if not route["free"] and budget_note.get("reason") == "spend_unknown":
            raise BridgeError("tollgate_required", "TollGate cannot establish daily spend")

        # Treat cached input as full price for a conservative estimate. The API does
        # not provide a billing receipt. Never label this as a reported charge.
        def estimate_usd(prompt, completion):
            return (
                prompt * Decimal(route["usd_per_mtok_input"])
                + completion * Decimal(route["usd_per_mtok_output"])
            ) / 1_000_000

        estimate = estimate_usd(size + 64, config.groq_max_output_tokens)
        if not route["free"] and (
            config.groq_max_cost_usd is None or estimate > config.groq_max_cost_usd
        ):
            raise BridgeError("provider_paid_budget", "Groq request exceeds its cost limit")
        body = {
            "model": model,
            "messages": [{"role": "user", "content": args.prompt}],
            "max_completion_tokens": config.groq_max_output_tokens,
            "stream": False,
        }
        evidence = {
            "agent": args.agent,
            "adapter": "groq_api",
            "selected_model": model,
            "tollgate_catalog_revision": catalog["catalog_revision"],
            "tools_enabled": False,
            "provider_request_count": 1,
            "reported_cost_usd": None,
        }
        try:
            key = await asyncio.to_thread(_resolve, self.settings)
        except Exception:
            key = None
        if (
            not isinstance(key, str)
            or not key
            or not key.isascii()
            or not key.isprintable()
            or " " in key
            or key in args.prompt
        ):
            raise BridgeError("agent_auth", "Groq credential unavailable or unsafe")
        await running({**evidence, "event": "provider_request_started"})
        try:
            status, raw = await self._post(body, key, args.timeout)
        except Exception:
            raise UncertainExecution(
                "provider_unknown", "Groq delivery could not be confirmed"
            ) from None
        if status != 200:
            if 400 <= status < 500 and status != 408:
                error = BridgeError("provider_rejected", "Groq rejected the request")
                error.provider_error = {
                    "provider": "groq",
                    "source": "provider_http_status",
                    "http_status": status,
                    "category": {
                        401: "authentication",
                        403: "authentication",
                        429: "rate_limit",
                    }.get(status, "provider"),
                }
                raise error
            raise UncertainExecution("provider_unknown", "Groq request outcome is unknown")
        try:
            result = json.loads(raw)
            (choice,) = result["choices"]
            message = choice["message"]
            text = message["content"]
            finish = choice["finish_reason"]
            if (
                result["model"] != model
                or finish not in ("stop", "length")
                or message.get("role") != "assistant"
                or message.get("tool_calls")
                or message.get("function_call")
                or not isinstance(text, str)
                or not text.strip()
                or key in text
            ):
                raise ValueError
            usage = result.get("usage") or {}
            for field in ("prompt_tokens", "completion_tokens"):
                n = usage.get(field)
                if type(n) is not int or n < 0:
                    raise ValueError
                evidence[field] = n
            if not evidence["prompt_tokens"] or not evidence["completion_tokens"]:
                raise ValueError
            evidence["estimated_cost_usd"] = str(
                estimate_usd(evidence["prompt_tokens"], evidence["completion_tokens"])
            )
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise UncertainExecution(
                "provider_protocol", "Groq completion could not be verified"
            ) from None
        return {
            "success": finish == "stop",
            "text": text,
            "scope": "agent_turn",
            "project_completion_verified": False,
            "evidence": {**evidence, "finish_reason": finish},
        }

    async def _post(self, body, key, timeout):
        async with httpx.AsyncClient(
            transport=self.transport, trust_env=False, follow_redirects=False, timeout=timeout
        ) as client:
            async with client.stream(
                "POST", GROQ.endpoint, json=body, headers={"Authorization": f"Bearer {key}"}
            ) as response:
                data = bytearray()
                if response.status_code == 200:
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        if len(data) + len(chunk) > 1048576:
                            raise ValueError
                        data.extend(chunk)
                return response.status_code, data
