"""Read a pinned TollGate model catalogue through its least-privilege MCP mode."""

from __future__ import annotations

import asyncio
import copy
import importlib
import json
import os
import sys
import time
from pathlib import Path

from kirabridge.agent_manager.tollgate_gate import TollGatePackageMismatch, load_pinned_tollgate
from kirabridge.bridge_core.models import BridgeError
from kirabridge.mcp_gateway.client import MCPClientPool, Peer

TOOL_NAME = "keys_kiros_capabilities"
CONTRACT = "tollgate.kiros.v1"
CACHE_SECONDS = 60.0
NEGATIVE_CACHE_SECONDS = 5.0
CALL_TIMEOUT_SECONDS = 3.0
TOTAL_TIMEOUT_SECONDS = 8.0
MAX_MODEL_CANDIDATES = 20


def _tool_payload(result):
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict):
        if isinstance(structured.get("result"), dict):
            return structured["result"]
        return structured
    for item in getattr(result, "content", ()) or ():
        text = getattr(item, "text", None)
        if not isinstance(text, str):
            continue
        try:
            envelope = json.loads(text)
        except (TypeError, ValueError):
            continue
        if isinstance(envelope, dict) and isinstance(envelope.get("result"), dict):
            return envelope["result"]
        if isinstance(envelope, dict) and envelope.get("contract") == CONTRACT:
            return envelope
    return None


def _project_prices(item):
    prices = []
    for price in item.get("prices", []):
        if (
            not isinstance(price, dict)
            or not isinstance(price.get("component"), str)
            or not isinstance(price.get("unit"), str)
            or not isinstance(price.get("currency"), str)
            or price.get("amount") is not None
            and not isinstance(price.get("amount"), str)
        ):
            raise ValueError("Invalid catalogue price")
        prices.append(
            {
                "component": price["component"],
                "quality_tier": price.get("quality_tier"),
                "variant": price.get("variant"),
                "conditions": price.get("conditions"),
                "amount": price.get("amount"),
                "currency": price["currency"],
                "unit": price["unit"],
                "status": price.get("status"),
                "checked_at": price.get("checked_at"),
                "revision": price.get("revision"),
            }
        )
    return prices


def _project_catalog(payload, requested_models, provider_id="openrouter"):
    if not isinstance(payload, dict) or payload.get("contract") != CONTRACT:
        raise ValueError("unexpected TollGate catalogue contract")
    matches = payload.get("matches")
    unknown = payload.get("unknown_capabilities")
    if not isinstance(matches, list) or not isinstance(unknown, list):
        raise ValueError("invalid TollGate catalogue result")

    requested = set(requested_models)
    projected, unknown_models = [], []
    for item in matches:
        if not isinstance(item, dict):
            raise ValueError("invalid TollGate model row")
        provider, model = item.get("provider"), item.get("model")
        capabilities = item.get("capabilities")
        if (
            provider != provider_id
            or not isinstance(model, str)
            or not model
            or model not in requested
            or not isinstance(capabilities, list)
            or any(not isinstance(value, str) for value in capabilities)
        ):
            continue
        projected.append(
            {
                "provider": provider,
                "model": model,
                "capabilities": sorted(set(capabilities)),
                "context_tokens": item.get("context_tokens"),
                "max_output_tokens": item.get("max_output_tokens"),
                "lifecycle": item.get("lifecycle"),
                "retire_on": item.get("retire_on"),
                "successor": item.get("successor"),
                "data_status": item.get("data_status"),
                "prices": _project_prices(item),
            }
        )
    unknown_prices = {}
    for item in unknown:
        if (
            isinstance(item, dict)
            and item.get("provider") == provider_id
            and isinstance(item.get("model"), str)
            and item["model"] in requested
        ):
            unknown_models.append(item["model"])
            unknown_prices[item["model"]] = _project_prices(item)

    found = {item["model"] for item in projected} | set(unknown_models)
    catalog_revision = payload.get("catalog_revision")
    sync = payload.get("sync")
    if not isinstance(catalog_revision, dict) or not isinstance(sync, dict):
        raise ValueError("TollGate catalogue omitted revision or sync status")
    return {
        "schema": "kirabridge.tollgate-model-catalog.v1",
        "source": "tollgate",
        "status": "stale" if sync.get("stale_warning") is True else "available",
        "contract": CONTRACT,
        "provider": provider_id,
        "requested_model_ids": sorted(requested),
        "models": sorted(projected, key=lambda item: item["model"]),
        "unknown_model_ids": sorted(set(unknown_models)),
        "unknown_capability_prices": unknown_prices,
        "missing_model_ids": sorted(requested - found),
        "catalog_revision": {
            "epoch": catalog_revision.get("epoch"),
            "revision": catalog_revision.get("revision"),
        },
        "sync": {
            "synced": sync.get("synced"),
            "stale_warning": sync.get("stale_warning"),
            "age_s": sync.get("age_s"),
            "last_ok_at": sync.get("last_ok_at"),
        },
    }


class TollGateModelCatalogReader:
    """Cached, read-only TollGate MCP lookup for the exact KiraBridge model candidates."""

    def __init__(self, settings, *, pool_factory=None, loader=None, clock=time.monotonic):
        self.settings = settings
        self.pool_factory = pool_factory or MCPClientPool
        self.loader = loader or load_pinned_tollgate
        self.clock = clock
        self._lock = asyncio.Lock()
        self._cache_key = None
        self._cache_value = None
        self._cache_at = 0.0
        self._failed_key = None
        self._failed_value = None
        self._failed_at = 0.0

    def _key(self, candidate_models, provider_id="openrouter"):
        return (
            provider_id,
            self.settings.source_commit,
            self.settings.source_package_sha256,
            os.environ.get("TOLLGATE_HOME", ""),
            tuple(sorted(set(candidate_models))),
        )

    @staticmethod
    def _unavailable(reason, provider_id="openrouter"):
        return {
            "schema": "kirabridge.tollgate-model-catalog.v1",
            "source": "tollgate",
            "status": "unavailable",
            "reason": reason,
            "provider": provider_id,
            "models": [],
            "unknown_model_ids": [],
            "missing_model_ids": [],
            "catalog_revision": None,
            "sync": None,
        }

    async def read_openrouter(self, candidate_models):
        return await self.read_provider("openrouter", candidate_models)

    async def read_provider(self, provider_id, candidate_models):
        if (
            not isinstance(candidate_models, (list, tuple, set, frozenset))
            or not candidate_models
            or len(candidate_models) > MAX_MODEL_CANDIDATES
            or any(not isinstance(model, str) or not model for model in candidate_models)
        ):
            return self._unavailable("invalid_model_candidates", provider_id)

        if self.settings is None:
            return self._unavailable("tollgate_unconfigured", provider_id)
        key = self._key(candidate_models, provider_id)
        now = self.clock()
        if key == self._cache_key and self._cache_value is not None:
            age = now - self._cache_at
            if age < CACHE_SECONDS:
                result = copy.deepcopy(self._cache_value)
                result["cached"] = True
                result["cache_age_ms"] = max(0, int(age * 1000))
                return result
        if (
            key == self._failed_key
            and self._failed_value is not None
            and now - self._failed_at < NEGATIVE_CACHE_SECONDS
        ):
            return copy.deepcopy(self._failed_value)

        async with self._lock:
            now = self.clock()
            if key == self._cache_key and self._cache_value is not None:
                age = now - self._cache_at
                if age < CACHE_SECONDS:
                    result = copy.deepcopy(self._cache_value)
                    result["cached"] = True
                    result["cache_age_ms"] = max(0, int(age * 1000))
                    return result
            if (
                key == self._failed_key
                and self._failed_value is not None
                and now - self._failed_at < NEGATIVE_CACHE_SECONDS
            ):
                return copy.deepcopy(self._failed_value)

            try:
                result = await self._fetch(sorted(set(candidate_models)), provider_id)
            except TimeoutError:
                result = self._unavailable("catalog_timeout", provider_id)
            except BridgeError as exc:
                result = self._unavailable(exc.code, provider_id)
            except Exception:
                result = self._unavailable("catalog_unavailable", provider_id)

            if result["status"] in {"available", "stale"}:
                self._cache_key = key
                self._cache_value = copy.deepcopy(result)
                self._cache_at = self.clock()
                self._failed_key = None
                self._failed_value = None
            elif key == self._cache_key and self._cache_value is not None:
                # Keep the last confirmed read, but expose its staleness and cause.
                result = copy.deepcopy(self._cache_value)
                result["status"] = "stale"
                result["reason"] = "catalog_refresh_failed"
                result["cached"] = True
                result["cache_age_ms"] = max(0, int((self.clock() - self._cache_at) * 1000))
            self._failed_key = key
            self._failed_value = copy.deepcopy(result)
            self._failed_at = self.clock()
            return result

    async def read_page(self, provider_id, offset=0):
        """Read one bounded text-model page independently of local task permissions."""
        if (
            provider_id not in ("openrouter", "groq")
            or type(offset) is not int
            or not 0 <= offset <= 10000
        ):
            raise ValueError("Invalid catalogue page")
        if self.settings is None:
            return self._unavailable("tollgate_unconfigured", provider_id)
        try:
            return await self._fetch([], provider_id, offset)
        except TimeoutError:
            return self._unavailable("catalog_timeout", provider_id)
        except BridgeError as exc:
            return self._unavailable(exc.code, provider_id)
        except Exception:
            return self._unavailable("catalog_unavailable", provider_id)

    async def _fetch(self, candidate_models, provider_id="openrouter", offset=0):
        try:
            tollgate = self.loader(self.settings)
        except TollGatePackageMismatch:
            raise BridgeError(
                "tollgate_package_mismatch", "Verify the installed TollGate package binding"
            ) from None
        catalog_mode = importlib.import_module("tollgate.mcp")
        if (
            Path(catalog_mode.__file__).resolve().parent != Path(tollgate.__file__).resolve().parent
            or getattr(catalog_mode, "CATALOG_ONLY_MODE_VERSION", 0) < 1
        ):
            raise BridgeError(
                "catalog_safe_mode_unavailable",
                "Pinned TollGate does not provide the isolated catalogue MCP mode",
            )
        data_home = Path(tollgate.data_home()).expanduser().resolve()
        peer = Peer(
            id="tollgate-model-catalog",
            command=sys.executable,
            args=("-m", "tollgate", "--catalog-only"),
            env={
                "HOME": str(Path.home()),
                "PATH": os.defpath,
                "PYTHONNOUSERSITE": "1",
                "TOLLGATE_HOME": str(data_home),
            },
            cwd=str(Path.home()),
        )
        async with asyncio.timeout(TOTAL_TIMEOUT_SECONDS):
            async with self.pool_factory(
                max_connections=1,
                call_timeout=CALL_TIMEOUT_SECONDS,
                max_catalog_bytes=65536,
            ) as pool:
                await pool.connect(peer)
                tools = await pool.list_tools(peer.id)
                if TOOL_NAME not in {getattr(tool, "name", None) for tool in tools}:
                    raise BridgeError(
                        "catalog_tool_unavailable",
                        "Pinned TollGate does not expose the catalog MCP tool",
                    )
                response = await pool.call(
                    peer.id,
                    TOOL_NAME,
                    {
                        "provider": provider_id,
                        "need": ["text"],
                        "model_ids": candidate_models,
                        "offset": offset,
                        "limit": MAX_MODEL_CANDIDATES,
                    },
                )
        if getattr(response, "isError", False):
            raise BridgeError("catalog_tool_error", "TollGate rejected the catalog read")
        payload = _tool_payload(response)
        if not candidate_models:
            if payload.get("offset") != offset:
                raise ValueError("Unexpected catalogue offset")
            candidate_models = [
                m["model"]
                for group in ("matches", "unknown_capabilities")
                for m in payload[group]
                if m.get("provider") == provider_id
            ]
        result = _project_catalog(payload, candidate_models, provider_id)
        result["offset"] = offset
        result["next_offset"] = payload.get("next_offset")
        result["cached"] = False
        result["cache_age_ms"] = 0
        return result
