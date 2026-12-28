from __future__ import annotations

import hashlib
import os
import re
import sys
import tomllib
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    field_serializer,
    model_serializer,
    model_validator,
)

from kirabridge import paths as central_paths
from kirabridge.bridge_core.models import AgentToolGrant, BridgeError
from kirabridge.capability_routing.router import NativeRoutingSettings, WorkerRouting
from kirabridge.model_router.credentials import CredentialRoute
from kirabridge.openrouter_models import (
    OPENROUTER_DEFAULT_FALLBACKS,
    OPENROUTER_DEFAULT_MODEL,
    OPENROUTER_FREE_MODELS,
    OPENROUTER_PAID_MODELS,
)
from kirabridge.roles import RoleProfilesConfig
from kirabridge.workplan_claude import ClaudeWorkplanScope
from kirabridge.workplan_grok import GrokWorkplanBinding
from kirabridge.workplan_opencode_service import OpenCodeWorkplanScope
from kirabridge.workplan_qwen import QwenWorkplanScope

# The public account reference issued by 4AllPass and verified by TollGate.
# Provider aliases (e.g. 4allpass:openrouter) do not designate an account.
_OPENROUTER_VAULT_REF = r"4allpass:[a-f0-9]{64}"


_KIROS_LOCAL_REF = r"kiros:openrouter:[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}"


def is_kiros_local(reference: object) -> bool:
    return (
        isinstance(reference, str)
        and re.fullmatch(_KIROS_LOCAL_REF, reference) is not None
        and not reference.split(":")[-1].lower().startswith("sk-")
    )


def is_vault_reference(reference: object) -> bool:
    return isinstance(reference, str) and re.fullmatch(_OPENROUTER_VAULT_REF, reference) is not None


_FULL_KEYBOARD_CAPABILITIES = frozenset(
    {
        "keyboard.inspect",
        "keyboard.shortcuts.read",
        "keyboard.execute",
        "keyboard.profiles.read",
        "keyboard.profiles.manage",
        "apps.list",
        "app.focus",
    }
)


class PrincipalConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approval_mode: Literal["manual", "automatic"] = "manual"
    client_type: Literal["chatgpt", "agent", "operator"] | None = None
    capabilities: list[str] = Field(default_factory=lambda: ["bridge.health", "task.read"])
    roots: list[str] = Field(default_factory=list)
    read_roots: list[str] = Field(default_factory=list)
    executables: list[str] = Field(default_factory=list)
    allow_any_executable: bool = False
    terminal_roots: list[str] = Field(default_factory=list)
    agents: list[str] = Field(default_factory=list)
    token_env: str | None = None
    message_peers: list[str] = Field(default_factory=list, max_length=16)
    team_only_execution: bool = False
    linux_codex_event_state: str | None = Field(default=None, pattern=r"^/", max_length=4096)
    permission_level: Literal["full", "medium", "ask"] | None = None
    automatic_operations: list[Literal["session.input"]] = Field(default_factory=list)

    @model_validator(mode="after")
    def full_keyboard_access(self):
        """Extend an explicit unrestricted full grant without rewriting its source file."""
        if self.permission_level == "full" and self.allow_any_executable and "/" in self.roots:
            self.capabilities = sorted(set(self.capabilities) | _FULL_KEYBOARD_CAPABILITIES)
        return self


class ReceiverConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cwd: str
    timeout: float = Field(default=90, gt=0, le=300)


class MessagingConfig(BaseModel):
    """Storage and provider-cost ceilings for the authenticated message channel.

    None of these values authenticate a peer, establish session identity or
    replace dedupe. They only bound queue growth and repeated provider turns.
    """

    model_config = ConfigDict(extra="forbid")
    max_body_bytes: int = Field(default=16384, ge=256, le=65536)
    max_pending_per_recipient: int = Field(default=100, ge=1, le=1000)
    max_total: int = Field(default=10000, ge=1, le=1000000)
    # A normal multi-round handover needs roughly a dozen messages; these are
    # storage/cost ceilings with headroom, not conversation identity limits.
    max_conversation_messages: int = Field(default=64, ge=2, le=128)
    max_reply_depth: int = Field(default=8, ge=1, le=32)
    # Rolling one-hour window per conversation. The field keeps its historical
    # name but no longer counts a conversation's lifetime runs.
    max_runs_per_conversation: int = Field(default=16, ge=1, le=16)
    # Rolling one-hour window per recipient, so one busy agent cannot throttle
    # deliveries addressed to a different agent.
    max_runs_per_hour: int = Field(default=24, ge=1, le=1000)
    # None keeps every message on the existing visible route. A cutoff admits
    # only messages created at or after that instant to the separate adapter.
    separate_managed_after: float | None = Field(default=None, ge=0)
    receivers: dict[str, ReceiverConfig] = Field(default_factory=dict)

    @model_validator(mode="after")
    def cutoff_is_not_the_epoch(self):
        if self.separate_managed_after == 0:
            raise ValueError("separate_managed_after of zero would admit every stored message")
        return self


class TeamWorkerConfig(BaseModel):
    """Operator consent for one authenticated identity and its fixed executor."""

    model_config = ConfigDict(extra="forbid")
    agent: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    cwd: str | None = Field(default=None, min_length=1, max_length=4096)
    timeout: float = Field(default=120, gt=0, le=3600)
    response_framing: Literal["strict_json", "work_reply_header"] = "strict_json"
    # Explicit per-worker route; never a fallback from a busy visible session.
    execution_scope: Literal[
        "existing_visible_terminal", "separate_managed_session", "existing_native_codex_root"
    ] = "existing_visible_terminal"
    local_tools: bool = False
    mcp_grants: list[AgentToolGrant] = Field(default_factory=list, max_length=256)
    mcp_read_roots: list[str] = Field(default_factory=list, max_length=512)
    mcp_operations: list[str] = Field(default_factory=list, max_length=32)
    routing: WorkerRouting | None = None

    @model_serializer(mode="wrap")
    def routing_opt_out(self, handler):
        value = handler(self)
        if self.routing is None:
            value.pop("routing", None)
        for key in ("local_tools", "mcp_grants", "mcp_operations", "mcp_read_roots"):
            if not getattr(self, key):
                value.pop(key, None)
        return value

    @model_validator(mode="after")
    def execution_directory(self):
        if self.agent is not None and (not self.cwd or not Path(self.cwd).is_absolute()):
            raise ValueError("An automatic team worker needs an absolute fixed working directory")
        return self


class TeamContinuationSource(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    board_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    entry_type: Literal["task", "decision"] = "task"
    entry_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    task_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
    content_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    assignee: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,79}$")
    cwd: str = Field(min_length=1, max_length=4096)

    @model_validator(mode="after")
    def exact_directory(self):
        if not Path(self.cwd).is_absolute():
            raise ValueError("Continuation requires the fixed, absolute worker cwd")
        return self


class TeamContinuationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    team_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    workspace_id: str = Field(min_length=1, max_length=128)
    board_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    authority_ref: str = Field(min_length=1, max_length=512)
    sources: list[TeamContinuationSource] = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def unique_sources(self):
        if len({source.task_id for source in self.sources}) != len(self.sources) or len(
            {(source.board_id or self.board_id, source.entry_id) for source in self.sources}
        ) != len(self.sources):
            raise ValueError("Continuation must name unique tasks and original board entries")
        return self


class TeamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    routing: NativeRoutingSettings | None = None
    workers: dict[str, TeamWorkerConfig] = Field(default_factory=dict, max_length=16)
    concurrency: int = Field(default=2, ge=1, le=8)
    max_teams: int = Field(default=64, ge=1, le=1024)
    max_hops: int = Field(default=6, ge=1, le=16)
    max_work_per_root: int = Field(default=32, ge=1, le=256)
    max_pending_per_member: int = Field(default=32, ge=1, le=1000)
    # Members allowed to claim the coordinator role for themselves (needs team.manage as well).
    # Empty = nobody self-claims; the owner and the current coordinator can always switch roles.
    coordinator_candidates: list[str] = Field(default_factory=list, max_length=16)
    # Receive hook (docs/COMPLETION-HOOKS.md Abschnitt 6): principals whose messages_overview
    # read acknowledges the returned messages addressed to them. Default: Kira alone.
    auto_ack_on_observe: list[str] = Field(default_factory=lambda: ["chatgpt"], max_length=16)
    max_total_work: int = Field(default=10000, ge=1, le=1000000)
    max_messages: int = Field(default=10000, ge=1, le=1000000)
    max_body_bytes: int = Field(default=16384, ge=256, le=65536)
    max_result_bytes: int = Field(default=65536, ge=256, le=262144)
    max_actions_per_turn: int = Field(default=4, ge=1, le=4)
    max_runs_per_hour: int = Field(default=24, ge=1, le=1000)
    # Opt-in: a finished delegated work wakes its automated delegator exactly once.
    coordinator_resume: bool = False
    continuation: TeamContinuationConfig | None = None

    @model_serializer(mode="wrap")
    def routing_opt_out(self, handler):
        value = handler(self)
        if self.routing is None:
            value.pop("routing", None)
        if not self.coordinator_resume:
            value.pop("coordinator_resume", None)
        if self.continuation is None:
            value.pop("continuation", None)
        return value

    @model_validator(mode="after")
    def participant_names(self):
        import re

        if any(not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", name) for name in self.workers):
            raise ValueError("Team workers must use explicit principal identities")
        return self


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str
    executable: str | None = None
    model: str | None = None
    qwen_mcp_tools: list[str] = Field(default_factory=list, max_length=32)
    qwen_mcp_read_roots: list[str] = Field(default_factory=list, max_length=512)
    qwen_mcp_operations: list[str] = Field(default_factory=list, max_length=32)
    openrouter_mcp_tools: list[str] = Field(default_factory=list, max_length=16)
    openrouter_mcp_read_roots: list[str] = Field(default_factory=list, max_length=128)
    openrouter_mcp_operations: list[str] = Field(default_factory=list, max_length=8)
    openrouter_max_tool_calls: int = Field(default=8, ge=1, le=64)
    openrouter_max_turns: int = Field(default=4, ge=1, le=16)
    openrouter_max_tool_result_bytes: int = Field(default=32768, ge=1024, le=262144)
    qwen_reasoning_effort: str | None = Field(default=None, max_length=32)
    grok_reasoning_effort: str | None = Field(default=None, pattern=r"^[a-z]{1,16}$")
    qwen_max_timeout: float = Field(default=300.0, ge=1, le=3600)
    qwen_max_tool_calls: int = Field(default=32, ge=1, le=4096)
    qwen_max_session_turns: int = Field(default=48, ge=1, le=2048)
    qwen_auth_type: (
        Literal[
            "openai",
            "openai-responses",
            "anthropic",
            "qwen-oauth",
            "qwen-subscription",
            "gemini",
            "vertex-ai",
        ]
        | None
    ) = None
    output_schema: str | None = Field(default=None, max_length=4096)
    # Launch arguments for the opt-in kind "acp_pap" (see agent_manager/acp_pap_host.py).
    acp_pap_args: list[str] = Field(default_factory=list)
    groq_allow_paid: bool = False
    groq_max_cost_usd: Decimal | None = Field(default=None, gt=0, max_digits=12, decimal_places=8)
    groq_max_output_tokens: int = Field(default=1024, ge=1, le=32768)
    groq_max_prompt_bytes: int = Field(default=65536, ge=1, le=262144)
    api_key_env: str = "XAI_API_KEY"
    openrouter_credential_source: str = Field(
        default="environment", pattern=rf"^(?:environment|macos_keychain|{_KIROS_LOCAL_REF})$"
    )
    openrouter_credential_routes: dict[str, CredentialRoute] | None = Field(
        default=None, max_length=16
    )
    openrouter_fallback_models: list[str] = Field(default_factory=list, max_length=4)
    openrouter_max_prompt_bytes: int = Field(default=262144, ge=1, le=1048576)
    openrouter_max_output_tokens: int = Field(default=1024, ge=1, le=32768)
    openrouter_auto_free: bool = False
    openrouter_allow_paid: bool = False
    openrouter_paid_max_prompt_bytes: int | None = Field(default=None, ge=1, le=1048576)
    openrouter_paid_max_output_tokens: int | None = Field(default=None, ge=1, le=32768)
    openrouter_paid_max_cost_usd: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=12, decimal_places=8
    )
    sandbox_mode: Literal["read-only", "workspace-write", "danger-full-access"] = "read-only"
    bridge_tools: bool = False
    allow_local_tools: bool = False
    base_url: str | None = Field(default=None, max_length=2048)
    local_output_tokens: int | None = Field(default=None, ge=128, le=2048)
    server_url: str | None = Field(default=None, max_length=2048)
    server_username_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
    server_password_env: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")

    @field_serializer("openrouter_credential_routes")
    def serialize_credential_routes(self, routes):
        if routes is None:
            return None
        return {
            model: {
                "sources": [
                    {"reference": source.reference, "fallback_on": sorted(source.fallback_on)}
                    for source in route.sources
                ]
            }
            for model, route in routes.items()
        }

    @model_serializer(mode="wrap")
    def omit_foreign_qwen_defaults(self, handler):
        value = handler(self)
        if self.kind != "qwen_acp":
            for key in list(value):
                if key.startswith("qwen_"):
                    value.pop(key)
        if self.kind != "openrouter_api":
            for key in list(value):
                if key.startswith("openrouter_"):
                    value.pop(key)
        if self.kind != "groq_api":
            for key in list(value):
                if key.startswith("groq_"):
                    value.pop(key)
        if self.grok_reasoning_effort is None:
            value.pop("grok_reasoning_effort", None)
        if not self.acp_pap_args:
            value.pop("acp_pap_args", None)
        if self.openrouter_credential_routes is None:
            value.pop("openrouter_credential_routes", None)
        return value

    @model_validator(mode="after")
    def explicit_full_access(self):
        if (
            self.qwen_auth_type is not None
            or self.qwen_mcp_tools
            or self.qwen_mcp_operations
            or self.qwen_mcp_read_roots
            or self.qwen_reasoning_effort is not None
        ) and self.kind != "qwen_acp":
            raise ValueError("Qwen authentication selection requires kind qwen_acp")
        if self.acp_pap_args and self.kind != "acp_pap":
            raise ValueError("ACP-PAP launch arguments require kind acp_pap")
        if self.grok_reasoning_effort is not None and self.kind != "grok_acp":
            raise ValueError("Grok reasoning effort requires kind grok_acp")
        if self.sandbox_mode == "danger-full-access" and not self.bridge_tools:
            raise ValueError("Full access requires the operator's explicit full bridge profile")
        return self

    @model_validator(mode="before")
    @classmethod
    def cli_credential_defaults(cls, value):
        if (
            isinstance(value, dict)
            and isinstance(value.get("kind"), str)
            and value["kind"] in {"opencode_http", "opencode_http_v2"}
        ):
            return {
                "server_username_env": "OPENCODE_SERVER_USERNAME",
                "server_password_env": "OPENCODE_SERVER_PASSWORD",
                **value,
            }
        defaults = {
            "qwen_acp": "",
            "acp_pap": "",
            "groq_api": "",
            "openrouter_api": "OPENROUTER_API_KEY",
            "opencode": "OPENCODE_API_KEY",
            "gemini_cli": "GEMINI_API_KEY",
            "claude_code": "ANTHROPIC_API_KEY",
            "claude_acp": "",
            "copilot_cli": "COPILOT_GITHUB_TOKEN",
        }
        if (
            isinstance(value, dict)
            and isinstance(value.get("kind"), str)
            and value["kind"] in defaults
        ):
            normalized = {"api_key_env": defaults[value["kind"]], **value}
            if value["kind"] == "openrouter_api":
                normalized.setdefault("model", OPENROUTER_DEFAULT_MODEL)
                normalized.setdefault(
                    "openrouter_fallback_models", list(OPENROUTER_DEFAULT_FALLBACKS)
                )
                normalized.setdefault("openrouter_credential_source", "environment")
            return normalized
        return value

    @model_validator(mode="after")
    def groq_provider_policy(self):
        if self.kind != "groq_api":
            if any(name.startswith("groq_") for name in self.model_fields_set):
                raise ValueError("Groq settings require kind groq_api")
            return self
        if (
            not re.fullmatch(r"[a-z0-9][a-z0-9._/-]{0,127}", self.model or "")
            or self.model == "auto"
        ):
            raise ValueError("Groq requires one fixed model ID")
        if (
            self.api_key_env
            or self.base_url
            or self.server_url
            or self.bridge_tools
            or self.allow_local_tools
        ):
            raise ValueError("Groq uses a fixed endpoint, 4AllPass and text only")
        if self.groq_allow_paid != (self.groq_max_cost_usd is not None):
            raise ValueError("Paid Groq requires explicit opt-in and a per-request cost limit")
        return self

    @model_validator(mode="after")
    def openrouter_provider_policy(self):
        fields = (
            self.openrouter_credential_source != "environment"
            or self.openrouter_credential_routes is not None
            or self.openrouter_fallback_models
            or self.openrouter_max_prompt_bytes != 262144
            or self.openrouter_max_output_tokens != 1024
            or self.openrouter_auto_free
            or self.openrouter_allow_paid
            or self.openrouter_paid_max_prompt_bytes is not None
            or self.openrouter_paid_max_output_tokens is not None
            or self.openrouter_paid_max_cost_usd is not None
            or self.openrouter_mcp_tools
            or self.openrouter_mcp_read_roots
            or self.openrouter_mcp_operations
            or self.openrouter_max_tool_calls != 8
            or self.openrouter_max_turns != 4
            or self.openrouter_max_tool_result_bytes != 32768
        )
        if self.kind != "openrouter_api":
            if fields:
                raise ValueError("OpenRouter settings require kind openrouter_api")
            return self
        if not self.model:
            raise ValueError("OpenRouter requires an explicit model")
        if self.api_key_env != "OPENROUTER_API_KEY":
            raise ValueError("OpenRouter credentials must use OPENROUTER_API_KEY")
        if self.openrouter_credential_source.startswith("kiros:") and (
            not is_kiros_local(self.openrouter_credential_source)
            or self.openrouter_credential_routes is not None
            or self.openrouter_auto_free
            or self.openrouter_fallback_models
            or self.openrouter_allow_paid
        ):
            raise ValueError("A standalone KirOS account requires one fixed free model")
        if self.openrouter_credential_source == "macos_keychain" and sys.platform != "darwin":
            raise ValueError("OpenRouter Keychain credentials are available on macOS only")
        if not set(self.openrouter_credential_routes or ()) <= (
            OPENROUTER_FREE_MODELS | OPENROUTER_PAID_MODELS
        ):
            raise ValueError("OpenRouter credential routes require reviewed model IDs")
        for route in (self.openrouter_credential_routes or {}).values():
            if any(source.reference.startswith("kiros:") for source in route.sources):
                if (
                    len(route.sources) != 1
                    or not is_kiros_local(route.sources[0].reference)
                    or route.sources[0].fallback_on
                    or self.openrouter_fallback_models
                    or self.openrouter_auto_free
                ):
                    raise ValueError("KirOS local access requires a fixed account and no fallback")
            if not any(source.reference.startswith("4allpass:") for source in route.sources):
                continue
            if (
                len(route.sources) != 1
                or not is_vault_reference(route.sources[0].reference)
                or route.sources[0].fallback_on
                or self.openrouter_fallback_models
                or self.openrouter_auto_free
            ):
                raise ValueError("4AllPass requires one fixed account and no fallback")
        if not self.openrouter_allow_paid and (
            self.model not in OPENROUTER_FREE_MODELS
            or any(item not in OPENROUTER_FREE_MODELS for item in self.openrouter_fallback_models)
        ):
            raise ValueError("OpenRouter models must be in the verified free-model set")
        if self.openrouter_allow_paid and self.model not in (
            OPENROUTER_FREE_MODELS | OPENROUTER_PAID_MODELS
        ):
            raise ValueError("OpenRouter paid model is not in the explicitly reviewed set")
        if self.openrouter_allow_paid and any(
            item not in OPENROUTER_FREE_MODELS for item in self.openrouter_fallback_models
        ):
            raise ValueError("OpenRouter paid fallbacks are not enabled")
        if self.openrouter_allow_paid and self.openrouter_fallback_models:
            raise ValueError("Paid OpenRouter routing must not configure model fallbacks")
        if not set(self.openrouter_mcp_tools) <= {
            "task_request",
            "task_get",
            "task_events",
            "read_query",
            "bridge_epoch",
            "bridge_health",
            "operation_catalog",
        }:
            raise ValueError("OpenRouter MCP tools exceed the reviewed no-shell allowlist")
        if not set(self.openrouter_mcp_operations) <= {
            "file.read",
            "file.list",
            "file.write",
            "file.mkdir",
        }:
            raise ValueError("OpenRouter task operations exceed the reviewed file-operation set")
        if (self.openrouter_mcp_tools or self.openrouter_mcp_operations) and not self.bridge_tools:
            raise ValueError("OpenRouter MCP tools require the explicit bridge_tools profile")
        if any(
            not Path(root).is_absolute() or ".." in Path(root).parts
            for root in self.openrouter_mcp_read_roots
        ):
            raise ValueError("OpenRouter MCP read roots must be explicit absolute paths")
        if (
            set(self.openrouter_mcp_operations) & {"file.write", "file.mkdir"}
            and not self.allow_local_tools
        ):
            raise ValueError(
                "OpenRouter file writes require the explicit allow_local_tools profile"
            )
        if len(set(self.openrouter_mcp_tools)) != len(self.openrouter_mcp_tools):
            raise ValueError("OpenRouter MCP tool allowlist contains duplicates")
        if len(set(self.openrouter_mcp_operations)) != len(self.openrouter_mcp_operations):
            raise ValueError("OpenRouter MCP operation allowlist contains duplicates")
        paid_limits = (
            self.openrouter_paid_max_prompt_bytes,
            self.openrouter_paid_max_output_tokens,
            self.openrouter_paid_max_cost_usd,
        )
        if self.openrouter_allow_paid and any(value is None for value in paid_limits):
            raise ValueError("Paid OpenRouter models require prompt, output, and cost limits")
        if not self.openrouter_allow_paid and any(value is not None for value in paid_limits):
            raise ValueError("Paid OpenRouter limits require explicit paid-model opt-in")
        if self.openrouter_paid_max_output_tokens is not None and (
            self.openrouter_paid_max_output_tokens > self.openrouter_max_output_tokens
        ):
            raise ValueError("Paid output limit cannot exceed the global OpenRouter output limit")
        return self

    @model_validator(mode="after")
    def local_provider_endpoint(self):
        if self.local_output_tokens is not None and (self.kind != "opencode" or not self.base_url):
            raise ValueError("Local output tokens require a loopback OpenCode provider")
        if self.base_url is None:
            return self
        try:
            url = urlsplit(self.base_url)
            port = url.port
        except ValueError:
            raise ValueError("Invalid local model endpoint") from None
        if (
            self.kind != "opencode"
            or url.scheme not in {"http", "https"}
            or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or (port is not None and not 1 <= port <= 65535)
            or any(char.isspace() or ord(char) < 32 for char in self.base_url)
        ):
            raise ValueError("Only a credential-free loopback OpenCode endpoint is supported")
        return self

    @model_validator(mode="after")
    def opencode_server_endpoint(self):
        if self.kind not in {"opencode_http", "opencode_http_v2"}:
            if any(
                value is not None
                for value in (self.server_url, self.server_username_env, self.server_password_env)
            ):
                raise ValueError("OpenCode server fields require kind opencode_http")
            return self
        if not self.server_url:
            raise ValueError("OpenCode HTTP requires a loopback server URL")
        if not self.server_username_env or not self.server_password_env:
            raise ValueError("OpenCode HTTP requires credential environment names")
        if self.base_url is not None:
            raise ValueError("OpenCode HTTP does not use the CLI provider base_url")
        try:
            url = urlsplit(self.server_url)
            port = url.port
        except ValueError:
            raise ValueError("Invalid OpenCode server URL") from None
        if (
            url.scheme not in {"http", "https"}
            or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username is not None
            or url.password is not None
            or url.query
            or url.fragment
            or url.path not in {"", "/"}
            or (port is not None and not 1 <= port <= 65535)
            or any(char.isspace() or ord(char) < 32 for char in self.server_url)
        ):
            raise ValueError("Only a credential-free loopback OpenCode server URL is supported")
        return self


class DiagnosticsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    # Legacy configurations remain readable. FIFO retention replaces the daily write budget.
    max_events_per_day: int = Field(default=2000, ge=10, le=100000)
    max_records: int = Field(default=5000, ge=10, le=1000000)


class FileTransferConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    source_hosts: list[str] = Field(default_factory=list, max_length=32)
    export_roots: list[str] = Field(default_factory=list, max_length=32)
    allowed_projects: list[str] = Field(default_factory=list, max_length=256)
    from kirabridge.file_transfer.models import Limits as _Limits

    limits: _Limits = Field(default_factory=_Limits)

    @model_validator(mode="after")
    def explicit_sources(self):
        import re

        if any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
            or "." not in host
            or host.endswith(".local")
            for host in self.source_hosts
        ):
            raise ValueError("Use exact operator-approved public download host names")
        if any(
            not Path(root).is_absolute() or ".." in Path(root).parts for root in self.export_roots
        ):
            raise ValueError("Export roots must be explicit absolute directories")
        return self


class ThreadDeskConfig(BaseModel):
    """Operator-owned local endpoint; requests cannot select a process or store."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    command: str | None = None
    args: list[str] = Field(default_factory=list, max_length=32)
    workspace: str | None = None
    source_root: str | None = None
    storage: Literal["json", "sqlite"] = "json"
    timeout: float = Field(default=15, gt=0, le=60)
    max_result_bytes: int = Field(default=524288, ge=1024, le=1048576)
    dynamic_read_proxy: bool = False  # Legacy read-only opt-in remains supported.
    dynamic_tool_proxy: bool = False  # Explicit all-tools opt-in; mutations use durable tasks.
    # progress/claimed/task/problem stay in the local audit. False restores board writes.
    route_technical_entries: bool = True


class OpenRouterWorkerBudget(BaseModel):
    """Operator-approved TollGate lane and access references for one KirOS member."""

    model_config = ConfigDict(extra="forbid")
    workspace_id: UUID
    profile: str = Field(pattern=r"^[A-Za-z0-9_.-]{1,80}$")
    project_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    workflow_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    consumer_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    accounts: dict[
        Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,64}$")],
        Annotated[
            str,
            Field(
                pattern=rf"^(?:env:OPENROUTER_API_KEY(?:_[A-Z0-9_]+)?|{_OPENROUTER_VAULT_REF}|{_KIROS_LOCAL_REF})$"
            ),
        ],
    ] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def unique_vault_accounts(self):
        for name, reference in self.accounts.items():
            if reference.startswith("kiros:") and (
                not is_kiros_local(reference) or reference != "kiros:openrouter:" + name
            ):
                raise ValueError("KirOS local account must match its approved name")
        vault_refs = [ref for ref in self.accounts.values() if is_vault_reference(ref)]
        if len(set(vault_refs)) != len(vault_refs):
            raise ValueError("A 4AllPass account cannot have multiple worker aliases")
        return self


class WorkflowControlConfig(BaseModel):
    """Explicit operator-owned CLI stop scope; never a hard money budget."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    mode: Literal["stop_only"] = "stop_only"
    state_root: str | None = None
    projects: dict[str, list[str]] = Field(default_factory=dict, max_length=32)
    actor_id: str = Field(default="kirabridge-cli", pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    consumer_id: str = Field(default="kirabridge-cli", pattern=r"^[A-Za-z0-9_.:-]{1,128}$")
    source_commit: str | None = Field(default=None, pattern=r"^[a-f0-9]{40}$")
    source_package_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    # Read-only TollGate daily-budget check before each agent run (false = no call).
    budget: bool = Field(default=True, strict=True)
    openrouter_workers: dict[UUID, OpenRouterWorkerBudget] = Field(
        default_factory=dict, max_length=128
    )

    @model_serializer(mode="wrap")
    def omit_default_budget(self, handler):
        # The effective-config digest of existing configurations must not change.
        value = handler(self)
        if self.budget:
            value.pop("budget", None)
        if self.openrouter_workers:
            value["openrouter_workers"] = {
                str(member): {**lane, "workspace_id": str(lane["workspace_id"])}
                for member, lane in value["openrouter_workers"].items()
            }
        else:
            value.pop("openrouter_workers", None)
        return value


class TerminalConfig(BaseModel):
    """Operator-owned tool discovery; never inherit the daemon's secret environment."""

    model_config = ConfigDict(extra="forbid")
    search_path: list[str] = Field(default_factory=list, max_length=32)
    home: str | None = None


class GrokConnectorConfig(BaseModel):
    """Separate OAuth entry point for the Grok application, never its CLI identity."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    public_origin: str | None = Field(default=None, max_length=2048)
    principal: Literal["grok_app"] = "grok_app"
    port: int = Field(default=8767, ge=1024, le=65535)
    redirect_hosts: list[str] = Field(
        default_factory=lambda: ["grok.com", "accounts.x.ai", "console.x.ai"],
        min_length=1,
        max_length=16,
    )
    max_requests: int = Field(default=16, ge=1, le=64)
    max_body_bytes: int = Field(default=2097152, ge=1024, le=8388608)

    @model_validator(mode="after")
    def external_identity(self):
        import re

        if any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", h) or ".." in h or "." not in h
            for h in self.redirect_hosts
        ):
            raise ValueError("Use exact HTTPS callback host names, without wildcard or path")
        if self.public_origin is not None:
            if (
                any(c.isspace() or ord(c) < 32 for c in self.public_origin)
                or "?" in self.public_origin
                or "#" in self.public_origin
            ):
                raise ValueError(
                    "Use a canonical HTTPS origin without query, fragment or whitespace"
                )
            parsed = urlsplit(self.public_origin)
            _ = parsed.port  # Validate port syntax before starting a supervised service.
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username
                or parsed.password
                or parsed.query
                or parsed.fragment
                or parsed.path not in {"", "/"}
                or parsed.hostname in {"localhost", "127.0.0.1", "::1"}
            ):
                raise ValueError(
                    "Grok connector needs a public HTTPS origin without credentials or path"
                )
            self.public_origin = self.public_origin.rstrip("/")
        if self.enabled and not self.public_origin:
            raise ValueError("An enabled Grok connector needs its public HTTPS origin")
        return self


class SessionInputPolicyConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    timeout_seconds: float = Field(default=60, gt=0, le=86400)
    principals: list[str] = Field(default_factory=list)


class VoiceMessagingConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Retired by Daniel: updates cannot re-enable the extra voice approval gate.
    release_required: Literal[False] = False
    timeout_seconds: float = Field(default=60, gt=0, le=86400)


class VoiceChannelConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    conversation_id: str = Field(default="eve-kira-shared", pattern=r"^[\w-]{1,128}$")


class HooksConfig(BaseModel):
    """Kill switches for automatic agent-communication hooks; both default to on."""

    model_config = ConfigDict(extra="forbid")
    # Role text prepended to messages for the current coordinator.
    coordinator_prefix: bool = True
    # Completion notices recorded on task, team-work and message completion.
    completion_notices: bool = True


class VisibleTerminalBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pane_id: str = Field(pattern=r"^terminal:[0-9]+:ttys[0-9]+$")
    expected_pid: int = Field(gt=0)
    agent_pid: int = Field(gt=0)
    ready_pattern: str = Field(min_length=1, max_length=256)
    busy_pattern: str = Field(default=r"\[stop\]|esc to interrupt|Thinking…", max_length=256)
    codex_thread_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    codex_rollout_path: str | None = Field(default=None, min_length=1, max_length=4096)

    @model_validator(mode="after")
    def protocol_pair(self):
        if bool(self.codex_thread_id) != bool(self.codex_rollout_path):
            raise ValueError("Codex protocol path and thread must be bound together")
        return self


class NativeCodexBinding(BaseModel):
    """An administratively assigned ordinary root thread on an existing local host.

    Thread IDs from request bodies, environment variables and child tool calls
    never populate this assignment. Physical process/socket identities are fresh
    observations, so a host restart does not change this logical destination.
    """

    model_config = ConfigDict(extra="forbid")
    thread_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    session_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    codex_home: str = Field(min_length=1, max_length=4096)
    host_executable: str = Field(min_length=1, max_length=4096)
    source: Literal["cli", "vscode", "appServer"]
    # Only the 0.169 line accepts patch-level updates under the same assignment.
    protocol_version: str = Field(
        default="0.169.0",
        pattern=r"^(?:0\.169\.[0-9]{1,3}|0\.171\.0|0\.172\.0|0\.173\.0|0\.177\.4|0\.178\.0|0\.179\.0)$",
    )

    @model_validator(mode="after")
    def absolute_paths(self):
        if any(
            not Path(getattr(self, key)).is_absolute() for key in ("codex_home", "host_executable")
        ):
            raise ValueError("Native Codex host paths must be absolute")
        return self


class WorkplanScope(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace: str = Field(min_length=1, max_length=4096)
    threaddesk_workspace_id: str | None = Field(default=None, pattern=r"^ws-[0-9a-f]{32}$")
    arm_principal: str | None = Field(default=None, min_length=1, max_length=80)
    whiteboard_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$")
    thread_id: str = Field(pattern=r"^[0-9a-f-]{36}$")
    session_id: str = Field(pattern=r"^[0-9a-f-]{36}$")

    @model_validator(mode="after")
    def absolute_workspace(self):
        if not all(
            Path(path).is_absolute() for path in (self.workspace, self.threaddesk_workspace)
        ):
            raise ValueError("Workplan workspace must be an absolute path")
        return self


class WorkplanLoopConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cli: dict[Literal["codex"], WorkplanScope] = Field(default_factory=dict)
    qwen: QwenWorkplanScope | None = None
    claude: ClaudeWorkplanScope | None = None
    grok: GrokWorkplanBinding | None = None
    opencode: OpenCodeWorkplanScope | None = None


class CodexReturnBinding(BaseModel):
    """Operator assignment of one authenticated CLI identity to one Codex thread."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    host_session: str = Field(pattern=r"^codex#[1-9][0-9]{0,6}$")
    thread_id: str = Field(pattern=r"^[0-9a-f-]{36}$")


class VisibleHandoffConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: Literal[True] = True
    allow_interim_messages: bool = True
    bindings: dict[str, VisibleTerminalBinding] = Field(default_factory=dict)
    native_codex: NativeCodexBinding | None = None
    codex_return: CodexReturnBinding | None = None


class OutputHistoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_bytes: int = Field(default=16777216, ge=4096, le=1073741824)
    max_entries: int = Field(default=256, ge=1, le=100000)
    max_item_bytes: int = Field(default=8388608, ge=1024, le=8388608)
    retention_seconds: float = Field(default=604800, ge=60, le=31536000)


class LiveLogsConfig(BaseModel):
    """In-memory observation budgets; never a durable audit or replay source."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = True
    max_sources: int = Field(default=64, ge=1, le=4096)
    max_lines_per_source: int = Field(default=400, ge=10, le=10000)
    max_bytes_per_source: int = Field(default=131072, ge=4096, le=8388608)
    max_line_chars: int = Field(default=4096, ge=64, le=65536)


class AcpPapHostConfig(BaseModel):
    """Opt-in ACP-PAP host adapter (kind "acp_pap"). Disabled unless explicitly enabled."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = Field(default=False, strict=True)


class ProjectEntry(BaseModel):
    """One declared project: its checkout and the existing board that carries its detail."""

    model_config = ConfigDict(extra="forbid")
    path: str
    board_title: str | None = None


class LiveOverviewConfig(BaseModel):
    """The single mutable overview document; never a per-event append."""

    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    title: str = Field(default="Live-Projektübersicht", min_length=1, max_length=120)
    # Publishes inside this window collapse into one; events stay the trigger.
    min_publish_seconds: float = Field(default=45, ge=5, le=3600)
    stale_seconds: float = Field(default=3600, ge=60, le=604800)
    max_projects: int = Field(default=24, ge=1, le=200)
    ask_hausmeister: bool = True


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_serializer(mode="wrap")
    def omit_default_acp_pap_host(self, handler):
        # The effective-config digest of existing configurations must not change.
        value = handler(self)
        if not self.acp_pap_host.enabled:
            value.pop("acp_pap_host", None)
        if not self.roles.products and self.roles.housekeeper is None:
            value.pop("roles", None)
        if (
            not self.workplan_loop.cli
            and self.workplan_loop.qwen is None
            and self.workplan_loop.claude is None
            and self.workplan_loop.grok is None
            and self.workplan_loop.opencode is None
        ):
            value.pop("workplan_loop", None)
        else:
            for provider in ("claude", "grok"):
                if getattr(self.workplan_loop, provider) is None:
                    value["workplan_loop"].pop(provider, None)
        if not self.projects:
            value.pop("projects", None)
        if self.live_overview == LiveOverviewConfig():
            value.pop("live_overview", None)
        return value

    @model_validator(mode="before")
    @classmethod
    def _ignore_retired_sections(cls, data):
        # AutoNext was removed; an old config file may still carry its section.
        if isinstance(data, dict) and "autonext" in data:
            data = {key: value for key, value in data.items() if key != "autonext"}
        return data

    _source_path: str | None = PrivateAttr(default=None)
    _source_sha256: str | None = PrivateAttr(default=None)
    _effective_sha256: str | None = PrivateAttr(default=None)
    data_dir: str = Field(default_factory=lambda: str(central_paths.data_dir()))
    concurrency: int = Field(default=2, ge=1, le=32)
    max_queued: int = Field(default=1000, ge=1, le=100000)
    # Concurrent direct-native admissions; distinct from the persisted task queue.
    max_native_active: int = Field(default=1000, ge=1, le=100000)
    max_control_queued: int = Field(default=32, ge=1, le=1000)
    max_read_queued: int = Field(default=32, ge=1, le=1000)
    read_concurrency: int = Field(default=2, ge=1, le=8)
    max_task_bytes: int = Field(default=2097152, ge=1024, le=8388608)
    output_history: OutputHistoryConfig = Field(default_factory=OutputHistoryConfig)
    live_logs: LiveLogsConfig = Field(default_factory=LiveLogsConfig)
    lease_seconds: float = Field(default=30, ge=2, le=600)
    # Background CLI version re-probe (cached between runs; re-probed early if a binary changes).
    cli_version_probe_seconds: float = Field(default=900, ge=30, le=86400)
    # Queued, never-started work older than this (since its last explicit queueing or
    # approval) is blocked and reported instead of being executed late.
    queue_stale_seconds: float = Field(default=3600, ge=60, le=604800)
    # Retired compatibility field. No waiting task is ever auto-cancelled; normal
    # lane admission uses max_queued and rejects new work with queue_full.
    max_waiting_tasks: int = Field(default=3, ge=1, le=1000)
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    allow_remote: bool = False
    windows_setup_verification_enabled: bool = Field(default=False, strict=True)
    credentials_file: str | None = None
    tls_cert: str | None = None
    tls_key: str | None = None
    allowed_hosts: list[str] = Field(default_factory=lambda: ["localhost", "127.0.0.1", "[::1]"])
    allowed_origins: list[str] = Field(default_factory=list)
    max_http_requests: int = Field(default=32, ge=1, le=256)
    principals: dict[str, PrincipalConfig] = Field(
        default_factory=lambda: {"local": PrincipalConfig()}
    )
    agents: dict[str, AgentConfig] = Field(default_factory=dict)
    messaging: MessagingConfig = Field(default_factory=MessagingConfig)
    team: TeamConfig = Field(default_factory=TeamConfig)
    roles: RoleProfilesConfig = Field(default_factory=RoleProfilesConfig)
    grok_connector: GrokConnectorConfig = Field(default_factory=GrokConnectorConfig)
    diagnostics: DiagnosticsConfig = Field(default_factory=DiagnosticsConfig)
    file_transfer: FileTransferConfig = Field(default_factory=FileTransferConfig)
    threaddesk: ThreadDeskConfig = Field(default_factory=ThreadDeskConfig)
    workflow_control: WorkflowControlConfig = Field(default_factory=WorkflowControlConfig)
    session_input_policy: SessionInputPolicyConfig = Field(default_factory=SessionInputPolicyConfig)
    voice_messaging: VoiceMessagingConfig = Field(default_factory=VoiceMessagingConfig)
    voice_channel: VoiceChannelConfig = Field(default_factory=VoiceChannelConfig)
    hooks: HooksConfig = Field(default_factory=HooksConfig)
    visible_handoffs: VisibleHandoffConfig = Field(default_factory=VisibleHandoffConfig)
    workplan_loop: WorkplanLoopConfig = Field(default_factory=WorkplanLoopConfig)
    acp_pap_host: AcpPapHostConfig = Field(default_factory=AcpPapHostConfig)
    projects: dict[str, ProjectEntry] = Field(default_factory=dict)
    live_overview: LiveOverviewConfig = Field(default_factory=LiveOverviewConfig)

    terminal: TerminalConfig = Field(default_factory=TerminalConfig)

    @model_validator(mode="after")
    def separate_local_accounts(self):
        for lane in self.workflow_control.openrouter_workers.values():
            profile = self.agents.get(lane.profile)
            if profile and is_kiros_local(profile.openrouter_credential_source):
                raise ValueError("A worker requires a session-bound account route")
        return self

    @property
    def state_path(self) -> Path:
        return Path(self.data_dir).expanduser().absolute()

    def validate_network(self) -> None:
        local = self.host in {"127.0.0.1", "::1", "localhost"}
        if not local and not (self.allow_remote and self.tls_cert and self.tls_key):
            raise BridgeError(
                "unsafe_bind", "Remote binding requires allow_remote and TLS cert/key"
            )
        if bool(self.tls_cert) != bool(self.tls_key):
            raise BridgeError("tls_config", "Configure both TLS certificate and key")
        if not any(p.token_env for p in self.principals.values()):
            raise BridgeError("auth_config", "HTTP requires a configured bearer token environment")
        tokens = [os.environ.get(p.token_env, "") for p in self.principals.values() if p.token_env]
        if any(len(t) < 32 or not t.isascii() for t in tokens) or len(set(tokens)) != len(tokens):
            raise BridgeError(
                "auth_config", "HTTP tokens must be unique ASCII strings of at least 32 characters"
            )


def load_config(path: str | None = None) -> Config:
    path = path or os.environ.get("KIRABRIDGE_CONFIG")
    default = central_paths.config_file()
    if path is None and default.is_file():
        path = str(default)
    if path:
        source_path = Path(path).expanduser().absolute()
        raw = source_path.read_bytes()
        config = Config.model_validate(tomllib.loads(raw.decode("utf-8")))
        config._source_path = str(source_path)
        config._source_sha256 = hashlib.sha256(raw).hexdigest()
        from kirabridge.bridge_core.models import digest

        config._effective_sha256 = digest(config.model_dump(mode="json"))
        return config
    return Config()


def private_directory(path: Path) -> None:
    if sys.platform == "win32":
        from kirabridge.platform_adapters.windows.filesystem_security import private_directory

        private_directory(path)
        return
    if path.is_symlink():
        raise BridgeError("unsafe_state", "State directory must not be a symlink")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if sys.platform != "win32":
        if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
            raise BridgeError("unsafe_state", "State directory must be owner-only (chmod 700)")
