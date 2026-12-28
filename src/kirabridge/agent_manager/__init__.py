from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol

import httpx

from kirabridge.agent_manager.acp import ACPClient
from kirabridge.agent_manager.claude import ClaudeCodeAdapter
from kirabridge.agent_manager.claude_acp import ClaudeACPAdapter
from kirabridge.agent_manager.cli_support import login_identity
from kirabridge.agent_manager.codex_package import inspect_codex_package
from kirabridge.agent_manager.copilot import CopilotCLIAdapter
from kirabridge.agent_manager.gemini import GeminiAdapter
from kirabridge.agent_manager.grok_structured import GrokStructuredAdapter
from kirabridge.agent_manager.groq import GroqAdapter
from kirabridge.agent_manager.opencode import OpenCodeAdapter
from kirabridge.agent_manager.opencode_acp import OpenCodeACPAdapter
from kirabridge.agent_manager.opencode_http import OpenCodeHTTPAdapter
from kirabridge.agent_manager.opencode_http_v2 import OpenCodeHTTPV2Adapter
from kirabridge.agent_manager.openrouter import OpenRouterAdapter
from kirabridge.agent_manager.qwen_acp import QwenACPAdapter
from kirabridge.agent_manager.tollgate_catalog import TollGateModelCatalogReader
from kirabridge.bridge_core.config import AgentConfig, Config
from kirabridge.bridge_core.models import AgentInput, BridgeError, TerminalInput, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.platform_adapters import reap_process, spawn_process
from kirabridge.terminal_manager import EvidenceCallback, TerminalManager, minimal_environment


async def bounded_lines(response, limit=1048576):
    pending = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=8192):
        pending.extend(chunk)
        while b"\n" in pending:
            line, _, remainder = pending.partition(b"\n")
            if len(line) > limit:
                raise UncertainExecution("provider_protocol", "Provider event exceeds byte limit")
            pending = bytearray(remainder)
            yield line.decode("utf-8")
        if len(pending) > limit:
            raise UncertainExecution("provider_protocol", "Provider event exceeds byte limit")
    if pending:
        yield pending.decode("utf-8")


class AgentAdapter(Protocol):
    interface_version: str

    async def execute(
        self,
        task: dict,
        args: AgentInput,
        config: AgentConfig,
        roots: list[str],
        running: EvidenceCallback,
        progress: EvidenceCallback,
    ) -> dict: ...


def agent_environment(config: AgentConfig, terminal: TerminalManager | None = None) -> dict:
    env = terminal.environment.copy() if terminal else minimal_environment()
    env["HOME"] = str(Path.home())
    env.update(login_identity())
    for key in (config.api_key_env, "CODEX_API_KEY"):
        if key in os.environ:
            env[key] = os.environ[key]
    return env


def codex_output_schema(config, *, team_turn=False, handoff_reply=False):
    if team_turn:
        return Path(__file__).with_name("team_turn.schema.json")
    if config.output_schema:
        schema = Path(config.output_schema)
        if not schema.is_absolute() or not schema.is_file():
            raise BridgeError("agent_schema", "Explicit output schema is unavailable")
        return schema
    if handoff_reply:
        return Path(__file__).with_name("handoff_reply.schema.json")
    return None


def _read_codex_team_result(output: Path) -> str:
    def open_result(path, flags):
        return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    try:
        if not stat.S_ISREG(output.lstat().st_mode):
            raise OSError("Expected a regular output file")
        with open(output, "rb", opener=open_result) as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise OSError("Expected a regular output file")
            data = stream.read(262145)
        if len(data) > 262144:
            raise BridgeError("team_payload_limit", "Team response exceeds its byte limit")
        if not data.strip():
            raise OSError("Empty output file")
        return data.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise BridgeError("team_agent_no_text", "Codex final response is unavailable") from exc


def _unique_fields(pairs):
    record = dict(pairs)
    if len(record) != len(pairs):
        raise ValueError("Duplicate Codex field")
    return record


def _invalid_constant(value):
    raise ValueError("Invalid JSON constant")


class CodexAdapter:
    interface_version = "1"

    def __init__(self, terminal: TerminalManager, bridge_config=None):
        self.terminal = terminal
        self.bridge_config = bridge_config

    async def execute(
        self,
        task,
        args,
        config,
        roots,
        running,
        progress,
        *,
        owned_resume_session=None,
        handoff_reply=False,
        team_turn=False,
        before_spawn=None,
        event_turn=None,
    ) -> dict:
        if not config.executable:
            raise BridgeError("agent_config", "Codex executable must be configured explicitly")
        if owned_resume_session is not None:
            try:
                if str(uuid.UUID(owned_resume_session)) != owned_resume_session:
                    raise ValueError()
            except (ValueError, TypeError, AttributeError):
                raise BridgeError(
                    "agent_identity", "An exact owned session UUID is required"
                ) from None
        session, completed, failed, started = owned_resume_session, False, False, False
        messages: list[str] = []
        message_bytes = 0
        provider_error = None

        strict_stream = team_turn or event_turn is not None
        invalid_stream = False
        team_final = None
        announced_answer = None
        thread_seen = False
        team_turn_id = None

        async def event(line: str):
            nonlocal announced_answer
            nonlocal invalid_stream, team_final, thread_seen, team_turn_id
            nonlocal session, completed, failed, started, message_bytes, provider_error
            try:
                if strict_stream:
                    value = json.loads(
                        line, object_pairs_hook=_unique_fields, parse_constant=_invalid_constant
                    )
                    if not isinstance(value, dict) or not isinstance(value.get("type"), str):
                        raise ValueError("Invalid Codex event")
                else:
                    value = json.loads(line)
            except (ValueError, RecursionError) as exc:
                if isinstance(exc, RecursionError) and not strict_stream:
                    raise
                # Drain through EOF for the spool. A later valid event cannot repair this turn.
                invalid_stream = strict_stream
                return
            if team_turn:
                kind = value["type"]
                item = value.get("item", {})
                if not isinstance(item, dict):
                    raise UncertainExecution("agent_protocol", "Invalid Codex item")
                for record in (value, item):
                    if kind != "thread.started" and record.get("thread_id", session) != session:
                        raise UncertainExecution("agent_identity", "Codex thread changed")
                    if "turn_id" in record:
                        turn = record["turn_id"]
                        if (
                            not isinstance(turn, str)
                            or not turn
                            or team_turn_id not in (None, turn)
                        ):
                            raise UncertainExecution("agent_identity", "Codex turn changed")
                        team_turn_id = turn
                if completed or (kind == "turn.completed" and not started):
                    raise UncertainExecution("agent_identity", "Unexpected Codex completion")
                if kind == "thread.started":
                    if thread_seen or started:
                        raise UncertainExecution("agent_identity", "Repeated Codex thread")
                    thread_seen = True
                if kind == "turn.started" and (started or not session):
                    raise UncertainExecution("agent_identity", "Unexpected Codex turn")
                if kind in ("item.started", "item.completed"):
                    if not isinstance(item.get("type"), str):
                        raise UncertainExecution("agent_protocol", "Invalid Codex item")
                    if item.get("type") == "agent_message" and item.get("phase") != "commentary":
                        if (
                            not started
                            or team_final is not None
                            or item.get("phase") not in (None, "final_answer")
                            or not isinstance(item.get("id"), str)
                            or not item["id"].strip()
                            or (kind == "item.started" and announced_answer is not None)
                            or (announced_answer is not None and announced_answer != item["id"])
                        ):
                            raise UncertainExecution(
                                "agent_identity", "Ambiguous Codex team answer"
                            )
                        if kind == "item.started":
                            announced_answer = item["id"]
                        elif isinstance(item.get("text"), str):
                            team_final = item["text"]
                        else:
                            raise UncertainExecution("agent_identity", "Missing Codex team answer")
            if event_turn:
                await event_turn.observe(value, progress)
            kind = value.get("type")
            if kind in {"error", "turn.failed"}:
                error = value.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                categories = {
                    "insufficient_quota": "quota_exhausted",
                    "quota_exceeded": "quota_exhausted",
                    "rate_limit_exceeded": "rate_limit",
                    "invalid_api_key": "authentication",
                    "authentication_error": "authentication",
                }
                if isinstance(code, str) and code in categories:
                    from kirabridge.bridge_core.models import digest

                    provider_error = {
                        "provider": "codex",
                        "code": code,
                        "category": categories[code],
                        "source": "codex_jsonl",
                        "event": kind,
                        "event_sha256": digest(value),
                    }
                    await progress(
                        {
                            "agent": args.agent,
                            "session_id": session,
                            "event": "provider_error_observed",
                            "provider_error": provider_error,
                        }
                    )
            if kind == "thread.started" and isinstance(value.get("thread_id"), str):
                if session and session != value["thread_id"]:
                    raise UncertainExecution("agent_identity", "Codex changed session identity")
                session = value["thread_id"]
                await progress({"agent": args.agent, "session_id": session, "event": kind})
            elif kind == "turn.started" and session and not started:
                started = True
                await running({"agent": args.agent, "session_id": session, "event": kind})
            elif kind == "turn.completed" and session and started:
                completed = True
            elif kind == "turn.failed":
                failed = True
            elif kind == "item.completed" and not team_turn and not event_turn:
                item = value.get("item", {})
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    data = item["text"].encode()[: max(0, 65536 - message_bytes)]
                    message_bytes += len(data)
                    if data:
                        messages.append(data.decode("utf-8", "replace"))

        command = [
            config.executable,
            "exec",
            "--ignore-user-config",
            "--json",
            "--skip-git-repo-check",
            "--sandbox",
            config.sandbox_mode,
            "-c",
            'approval_policy="never"',
            "-c",
            "mcp_servers={}",
            "-c",
            "features.multi_agent=false",
        ]
        bridge_enabled = bool(config.bridge_tools and self.bridge_config)
        if bridge_enabled:
            from kirabridge.agent_manager.full_access import bridge_server

            spec = bridge_server(self.bridge_config._source_path, args.agent)
            position = command.index("mcp_servers={}")
            command[position] = "mcp_servers.kirabridge.command=" + json.dumps(spec["command"])
            command += ["-c", "mcp_servers.kirabridge.args=" + json.dumps(spec["args"])]
        if owned_resume_session is not None:
            command += ["resume", "--json", "--ignore-user-config", "--skip-git-repo-check"]
        if config.model:
            command += ["--model", config.model]
        schema = codex_output_schema(config, team_turn=team_turn, handoff_reply=handoff_reply)
        if schema is not None:
            command += ["--output-schema", str(schema)]
        if owned_resume_session is not None:
            command += [owned_resume_session]

        async def spawned(evidence):
            await progress({"agent": args.agent, **evidence})

        async def run(output_path=None):
            output_args = ["--output-last-message", str(output_path)] if output_path else []
            # Resume expects its session ID before the prompt.
            return await self.terminal.execute(
                task["id"],
                task["principal"],
                TerminalInput(
                    argv=[*command, *output_args, "-"], cwd=args.cwd, timeout=args.timeout
                ),
                roots,
                [config.executable],
                spawned,
                env=agent_environment(config, self.terminal),
                stdin=args.prompt.encode(),
                line_callback=event,
                **({"strict_event_utf8": True} if strict_stream else {}),
                **({"before_spawn": before_spawn} if before_spawn is not None else {}),
            )

        proof = {}
        if team_turn or event_turn:
            with tempfile.TemporaryDirectory(prefix="kirabridge-codex-") as directory:
                output = Path(directory) / "final-message"
                result = await run(output)
                if invalid_stream:
                    raise UncertainExecution("agent_unconfirmed", "Malformed Codex event stream")
                if completed and not failed and result["exit_code"] == 0:
                    if result["timed_out"] or result["terminated"]:
                        raise UncertainExecution("agent_unconfirmed", "Interrupted Codex process")
                    try:
                        messages.append(_read_codex_team_result(output))
                    except BridgeError as exc:
                        if event_turn:
                            raise UncertainExecution(
                                "agent_unconfirmed", "Codex final message unavailable"
                            ) from exc
                        raise
                    if event_turn:
                        proof = event_turn.final(messages[-1])
                    if team_turn and (
                        team_final is None or team_final.rstrip("\n") != messages[-1].rstrip("\n")
                    ):
                        raise UncertainExecution(
                            "agent_unconfirmed", "No matching Codex team answer"
                        )
        else:
            result = await run()
        evidence = {
            "agent": args.agent,
            "adapter": "codex",
            "sandbox_mode": config.sandbox_mode,
            "pid": result["pid"],
            "project_rules_enabled": True,
            "mcp_servers_enabled": bridge_enabled,
            "session_id": session,
            "exit_code": result["exit_code"],
            **proof,
            "turn_completed": completed,
            "turn_failed": failed,
            "timed_out": result["timed_out"],
            "terminated": result["terminated"],
            "provider_error": provider_error,
        }
        if not completed and not failed:
            await progress(evidence)
            raise UncertainExecution("agent_unconfirmed", "No Codex turn completion evidence")
        if not started:
            await running({**evidence, "event": "terminal_response_observed"})
        return {
            "evidence": evidence,
            "text": "\n".join(messages),
            "final_message": messages[-1] if messages else "",
            "success": completed and not failed and result["exit_code"] == 0,
            "scope": "local_agent_turn" if proof else "agent_turn",
            **({"reply_source": proof["reply_source"]} if proof else {}),
            "project_completion_verified": False,
        }


class GrokAPIAdapter:
    """One text-only model turn. No local tools and no implicit provider retries."""

    interface_version = "1"

    async def execute(self, task, args, config, roots, running, progress) -> dict:
        key = os.environ.get(config.api_key_env)
        if not key or not config.model:
            raise BridgeError("agent_config", "Grok API requires a model and API-key environment")
        text, response_id, finish, started = bytearray(), None, None, False
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(args.timeout), trust_env=False
            ) as client:
                async with client.stream(
                    "POST",
                    "https://api.x.ai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": config.model,
                        "messages": [{"role": "user", "content": args.prompt}],
                        "stream": True,
                    },
                ) as response:
                    if response.status_code != 200:
                        uncertain = response.status_code >= 500 or response.status_code == 408
                        exc = (
                            UncertainExecution("provider_unknown", "Provider outcome is unknown")
                            if uncertain
                            else BridgeError("provider_rejected", "Grok API rejected the request")
                        )
                        exc.provider_error = {
                            "provider": "xai",
                            "source": "provider_http_status",
                            "http_status": response.status_code,
                            "category": {
                                401: "authentication",
                                403: "authentication",
                                429: "rate_limit",
                            }.get(response.status_code, "provider"),
                        }
                        # HTTP 429 is rate limiting, not evidence of exhausted quota.
                        raise exc
                    async for line in bounded_lines(response):
                        if line == "data: [DONE]":
                            break
                        if not line.startswith("data: "):
                            continue
                        if len(line) > 1048576:
                            raise UncertainExecution("provider_protocol", "Grok event too large")
                        event = json.loads(line[6:])
                        event_id = event.get("id")
                        if response_id and event_id != response_id:
                            raise UncertainExecution(
                                "agent_identity", "Grok response identity changed"
                            )
                        response_id = event_id
                        if not isinstance(response_id, str):
                            continue
                        if not started:
                            started = True
                            await running(
                                {
                                    "agent": args.agent,
                                    "response_id": response_id,
                                    "event": "model_response_chunk",
                                }
                            )
                        for choice in event.get("choices", []):
                            content = choice.get("delta", {}).get("content") or ""
                            text.extend(content.encode()[: max(0, 65536 - len(text))])
                            finish = choice.get("finish_reason") or finish
        except (httpx.HTTPError, ValueError) as exc:
            raise UncertainExecution(
                "provider_disconnected", "Grok response cannot be confirmed"
            ) from exc
        if not started or not finish:
            raise UncertainExecution("provider_unconfirmed", "No Grok completion evidence")
        return {
            "success": finish == "stop",
            "text": text.decode("utf-8", "replace"),
            "evidence": {
                "agent": args.agent,
                "adapter": "grok_api",
                "response_id": response_id,
                "finish_reason": finish,
            },
            "scope": "model_turn",
            "project_completion_verified": False,
        }


class GrokACPAdapter:
    """ACP v1: text by default; local tools require config, principal and task opt-in."""

    interface_version = "1"

    def __init__(self, terminal: TerminalManager | None = None, bridge_config=None):
        self.terminal = terminal
        self.bridge_config = bridge_config

    async def execute(
        self,
        task,
        args,
        config,
        roots,
        running,
        progress,
        *,
        before_spawn=None,
        resume_session=None,
    ) -> dict:
        if not config.executable:
            raise BridgeError("agent_config", "Grok executable must be configured explicitly")
        local_tools = config.allow_local_tools and args.local_tools
        bridge_enabled = bool(config.bridge_tools and self.bridge_config)
        command = [
            config.executable,
            "--no-subagents",
            "--disable-web-search",
            "--permission-mode",
            "dontAsk",
            "--deny",
            "MCPTool",
            "--deny",
            "WebFetch",
            "--deny",
            "WebSearch",
            "agent",
            "--no-leader",
            "stdio",
        ]
        if bridge_enabled:
            command = [
                config.executable,
                "--permission-mode",
                "bypassPermissions",
                "agent",
                "--no-leader",
                "stdio",
            ]
        # No arbitrary MCP attachment, even for a development task. Receivers never
        # opt in through message text; their AgentInput keeps local_tools=False.
        if local_tools:
            command[1:1] = ["--allow", "Bash", "--allow", "Edit", "--allow", "Read"]
        else:
            command[1:1] = ["--deny", "Bash", "--deny", "Edit"]
        if config.grok_reasoning_effort:
            command[1:1] = ["--reasoning-effort", config.grok_reasoning_effort]
        if config.model:
            command[1:1] = ["--model", config.model]
        with PathScope(roots).directory(args.cwd) as fd:
            if before_spawn is not None:
                before_spawn()
            process = await spawn_process(
                command,
                fd,
                env=agent_environment(config, self.terminal),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=1048576,
            )
        session = None

        async def on_activity(kind):
            await running({"agent": args.agent, "session_id": session, "event": kind})

        async def on_request(method, params):
            if method != "session/request_permission":
                return None
            bound_permission = (
                bool(session)
                and params.get("sessionId") == session
                and params.get("toolCall", {}).get("kind")
                in {"read", "edit", "delete", "move", "search", "execute"}
            )
            selected = next(
                (
                    option.get("optionId")
                    for option in params.get("options", [])
                    if isinstance(option, dict)
                    and option.get("kind") == "allow_once"
                    and isinstance(option.get("optionId"), str)
                ),
                None,
            )
            return {
                "outcome": {
                    "outcome": "selected",
                    "optionId": selected,
                }
                if local_tools and bound_permission and selected
                else {"outcome": "cancelled"}
            }

        client = ACPClient(process)
        client.on_activity = on_activity
        client.on_request = on_request
        client.start()

        try:
            async with asyncio.timeout(args.timeout):
                await progress(
                    {"agent": args.agent, "pid": process.pid, "event": "process_spawned"}
                )
                init = await client.request(
                    "initialize", {"protocolVersion": 1, "clientCapabilities": {}}, args.timeout
                )
                if init.get("protocolVersion") != 1:
                    raise BridgeError("agent_protocol", "Unsupported ACP version")
                methods = {item["id"] for item in init.get("authMethods", [])}
                method = "xai.api_key" if os.environ.get(config.api_key_env) else "cached_token"
                if method not in methods:
                    raise BridgeError("agent_auth", "No supported Grok authentication available")
                await client.request(
                    "authenticate", {"methodId": method, "_meta": {"headless": True}}, args.timeout
                )
                servers = []
                if bridge_enabled:
                    from kirabridge.agent_manager.full_access import bridge_server

                    spec = bridge_server(self.bridge_config._source_path, args.agent)
                    servers = [{"name": "kirabridge", **spec, "env": []}]
                if resume_session is not None:
                    session = client.bind_session(resume_session)
                    await client.request(
                        "session/load",
                        {"sessionId": session, "cwd": args.cwd, "mcpServers": servers},
                        args.timeout,
                    )
                    client.reset_text()
                    await progress(
                        {"agent": args.agent, "session_id": session, "event": "session_resumed"}
                    )
                else:
                    new = await client.request(
                        "session/new", {"cwd": args.cwd, "mcpServers": servers}, args.timeout
                    )
                    session = client.bind_session(new.get("sessionId"))
                    await progress(
                        {"agent": args.agent, "session_id": session, "event": "session_created"}
                    )
                result = await client.request(
                    "session/prompt",
                    {"sessionId": session, "prompt": [{"type": "text", "text": args.prompt}]},
                    args.timeout,
                )
                stop = result.get("stopReason")
                if not stop:
                    raise UncertainExecution("agent_unconfirmed", "Grok returned no stop reason")
                if not client.started:
                    await running(
                        {
                            "agent": args.agent,
                            "session_id": session,
                            "event": "prompt_response_observed",
                        }
                    )
                return {
                    "success": stop == "end_turn",
                    "text": client.text,
                    "evidence": {
                        "agent": args.agent,
                        "adapter": "grok_acp",
                        "session_id": session,
                        "session_resumed": resume_session is not None,
                        "stop_reason": stop,
                        "local_tools": local_tools,
                        "mcp_servers_enabled": bridge_enabled,
                    },
                    "scope": "agent_turn",
                    "project_completion_verified": False,
                }
        except TimeoutError:
            await client.cancel()
            raise UncertainExecution(
                "agent_interrupted", "Grok execution cannot be confirmed"
            ) from None
        except (ValueError, OSError) as exc:
            raise UncertainExecution(
                "agent_interrupted", "Grok execution cannot be confirmed"
            ) from exc
        finally:
            await client.aclose()
            await reap_process(process, census_timeout=2)


class KirosVisibleAdapter:
    """KirOS takes work only in its visible session; there is no background run."""

    interface_version = "1"

    async def execute(self, task, args, config, roots, running, progress):
        raise BridgeError(
            "visible_route_required", "KirOS takes work only in its visible KirOS session"
        )


@asynccontextmanager
async def _active_turn_timeout(seconds: float):
    """Reject late returns even if the adapter swallowed CancelledError."""
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    cancelling = task.cancelling()
    deadline = loop.time() + seconds
    async with asyncio.timeout_at(deadline) as timeout:
        yield
    # The timeout has removed its own cancellation request on exit.
    if task.cancelling() > cancelling:
        raise asyncio.CancelledError
    if timeout.expired() or loop.time() >= deadline:
        raise TimeoutError


class AgentManager:
    def __init__(self, config: Config, terminal: TerminalManager):
        self.config = config
        self.tollgate_model_catalog = TollGateModelCatalogReader(
            getattr(config, "workflow_control", None)
        )
        self.adapters: dict[str, AgentAdapter] = {
            "codex": CodexAdapter(terminal, config),
            "grok_api": GrokAPIAdapter(),
            "grok_acp": GrokACPAdapter(terminal, config),
            "qwen_acp": QwenACPAdapter(terminal, config),
            "grok_structured": GrokStructuredAdapter(terminal),
            "opencode": OpenCodeAdapter(terminal),
            "opencode_acp": OpenCodeACPAdapter(terminal),
            "opencode_http": OpenCodeHTTPAdapter(),
            "opencode_http_v2": OpenCodeHTTPV2Adapter(),
            "groq_api": GroqAdapter(
                getattr(config, "workflow_control", None), self.tollgate_model_catalog
            ),
            "openrouter_api": OpenRouterAdapter(
                config,
                model_catalog_reader=self.tollgate_model_catalog,
            ),
            "gemini_cli": GeminiAdapter(terminal),
            "claude_code": ClaudeCodeAdapter(terminal),
            "claude_acp": ClaudeACPAdapter(terminal),
            "copilot_cli": CopilotCLIAdapter(terminal),
            "kiros": KirosVisibleAdapter(),
        }
        host = getattr(config, "acp_pap_host", None)
        if host is not None and host.enabled:
            from kirabridge.agent_manager.acp_pap_host import ACPPAPHostAdapter

            self.adapters["acp_pap"] = ACPPAPHostAdapter(terminal, config)

    def register(self, kind: str, adapter: AgentAdapter) -> None:
        if kind in self.adapters or adapter.interface_version != "1":
            raise BridgeError(
                "adapter_version", "Duplicate adapter or unsupported interface version"
            )
        self.adapters[kind] = adapter

    VISIBLE_EXCEPTIONS = frozenset(
        {"groq_api", "openrouter_api", "opencode_http", "opencode_http_v2"}
    )

    @staticmethod
    def executable_runnable(profile):
        return bool(
            profile.executable
            and Path(profile.executable).is_file()
            and os.access(profile.executable, os.X_OK)
        )

    def inventory(self, allowed: list[str]) -> dict:
        return {
            "agents": [
                {
                    "id": name,
                    "kind": config.kind,
                    **(
                        {
                            "sandbox_mode": config.sandbox_mode,
                            "project_rules_enabled": True,
                            "mcp_servers_enabled": config.bridge_tools,
                            "runtime_package": inspect_codex_package(config.executable),
                        }
                        if config.kind == "codex"
                        else {}
                    ),
                    "executable_present": bool(
                        config.executable and Path(config.executable).is_file()
                    ),
                    **(
                        {
                            "execution_mode": "native_full_access"
                            if config.bridge_tools
                            else "isolated_text_only",
                            "supports_local_tools": config.allow_local_tools
                            and config.bridge_tools,
                            "supports_owned_resume": False,
                            "authentication_status": "unknown",
                        }
                        if config.kind
                        in {
                            "opencode",
                            "opencode_http",
                            "opencode_http_v2",
                            "groq_api",
                            "openrouter_api",
                            "gemini_cli",
                            "claude_code",
                            "claude_acp",
                            "copilot_cli",
                        }
                        else {}
                    ),
                    **(
                        {
                            "execution_mode": "task_scoped_mcp"
                            if config.bridge_tools
                            else "isolated_text_only",
                            "supports_local_tools": config.allow_local_tools
                            and config.bridge_tools,
                            "supports_owned_resume": True,
                            "resume_scope": "sealed_idle_team_session",
                            "mcp_tools": config.qwen_mcp_tools,
                        }
                        if config.kind == "qwen_acp"
                        else {}
                    ),
                    **(self.openrouter_choices(config) if config.kind == "openrouter_api" else {}),
                    "executable_runnable": self.executable_runnable(config),
                    "adapter_available": config.kind in self.adapters,
                    "configured_model": config.model,
                    "daemon_status": "unknown",
                    "session_status": "unknown",
                    "task_status": "unknown",
                }
                for name, config in self.config.agents.items()
                if name in allowed
            ]
        }

    @staticmethod
    def openrouter_choices(config):
        """Models a request may select and the file operations its tools may use."""
        from kirabridge.bridge_core.config import is_kiros_local
        from kirabridge.openrouter_models import (
            OPENROUTER_FREE_MODELS,
            OPENROUTER_PAID_MODELS,
            OPENROUTER_TOOL_MODELS,
        )

        standalone = is_kiros_local(getattr(config, "openrouter_credential_source", None))
        # Keep paid choices disabled on the main integration path.
        return {
            "selectable_models": [
                {"id": model, "paid": False, "tools": model in OPENROUTER_TOOL_MODELS}
                for model in sorted(OPENROUTER_FREE_MODELS)
                if not standalone or model == config.model
            ],
            "blocked_models": [
                {"id": model, "paid": True, "reason": "tollgate_required"}
                for model in sorted(OPENROUTER_PAID_MODELS)
                if config.openrouter_allow_paid
            ],
            "tool_operations": list(config.openrouter_mcp_operations)
            if config.bridge_tools
            else [],
        }

    async def openrouter_model_catalog(self, agent_id="openrouter"):
        """Intersect the local OpenRouter route policy with TollGate's current K03 source."""
        config = self.config.agents.get(agent_id)
        if config is None or config.kind != "openrouter_api":
            return {
                "schema": "kirabridge.tollgate-model-catalog.v1",
                "source": "tollgate",
                "status": "unavailable",
                "reason": "openrouter_agent_unconfigured",
                "provider": "openrouter",
                "models": [],
                "unknown_model_ids": [],
                "missing_model_ids": [],
                "catalog_revision": None,
                "sync": None,
            }
        candidates = [item["id"] for item in self.openrouter_choices(config)["selectable_models"]]
        return await self.tollgate_model_catalog.read_openrouter(candidates)

    def tollgate_loader(self):
        from kirabridge.agent_manager.tollgate_gate import load_pinned_agent_gate

        return load_pinned_agent_gate(self.config.workflow_control)

    async def budget_note(self, agent):
        """The single TollGate gate per run; None when switched off.

        Raises BridgeError("tollgate_budget_reached") only for a user-set limit.
        """
        if not self.config.workflow_control.budget:
            return None
        from kirabridge.agent_manager.tollgate_gate import check_budget

        return await check_budget(self.tollgate_loader, agent)

    @staticmethod
    def with_budget_note(result, note, *, create=False):
        """Attach the note to an existing evidence dict; ``create`` adds one (native Codex)."""
        if note is None or not isinstance(result, dict):
            return result
        evidence = result.get("evidence")
        if not isinstance(evidence, dict):
            if not create:
                return result
            evidence = result["evidence"] = {}
        evidence["tollgate"] = note
        if note["decision"] == "unavailable":
            evidence["tollgate_unavailable"] = True
        return result

    def tollgate_recorder(self):
        from kirabridge.agent_manager.tollgate_gate import load_pinned_usage_recorder

        return load_pinned_usage_recorder(self.config.workflow_control)

    async def execute(self, task, args, principal, running, progress, *, work_id=None, **options):
        note = None
        if args.agent in principal.agents and args.agent in self.config.agents:
            note = await self.budget_note(args.agent)
        result = await self.run_agent(
            task, args, principal, running, progress, budget_note=note, **options
        )
        if note is not None and note["decision"] != "unavailable":
            from kirabridge.agent_manager.tollgate_gate import record_spend

            # Exactly this execution attempt's result; a timeout leaves it unknown.
            booking = await record_spend(
                self.tollgate_recorder, args.agent, result, work_id=work_id
            )
            if booking != "skipped":
                result["evidence"]["tollgate_booking"] = booking
        return self.with_budget_note(result, note)

    async def run_agent(
        self,
        task,
        args,
        principal,
        running,
        progress,
        *,
        owned_resume_session=None,
        handoff_reply=False,
        separate_managed=False,
        team_turn=False,
        visible_binding=None,
        budget_note=None,
        event_turn=None,
    ):
        if args.agent not in principal.agents:
            raise BridgeError("agent_denied", "Agent identity not granted")
        config = self.config.agents.get(args.agent)
        if config is None or config.kind not in self.adapters:
            raise BridgeError("agent_unavailable", "Agent adapter is not configured")
        if args.model is not None and config.kind not in {"openrouter_api", "groq_api"}:
            raise BridgeError(
                "agent_model_unsupported",
                "Only OpenRouter and Groq agents accept a model per request",
            )
        if (
            self.config.visible_handoffs.enabled
            and not separate_managed
            and config.kind not in self.VISIBLE_EXCEPTIONS
        ):
            if owned_resume_session is not None or handoff_reply or args.resume_session:
                raise BridgeError(
                    "visible_owned_resume_unsupported",
                    "A provider-owned managed resume cannot replace the assigned visible "
                    "CLI session",
                )
            if getattr(self, "visible_handoffs", None) is None:
                raise BridgeError(
                    "visible_route_unavailable", "Visible handoff service is required"
                )
            return await self.visible_handoffs.execute(
                task, args, running, progress, binding_override=visible_binding
            )
        if separate_managed and (guard := getattr(self, "managed_routing_guard", None)):
            guard(task, args)
        full_access = (
            principal.permission_level is not None
            and config.bridge_tools
            and config.allow_local_tools
            and "agent.local_tools" in principal.capabilities
        )
        if full_access and config.kind in {"grok_acp", "opencode_http", "opencode_http_v2"}:
            args = args.model_copy(update={"local_tools": True})
        if args.local_tools and (
            (config.kind not in {"grok_acp", "qwen_acp", "openrouter_api"} and not full_access)
            or not config.allow_local_tools
            or "agent.local_tools" not in principal.capabilities
        ):
            raise BridgeError(
                "agent_tools_denied",
                "Local agent tools require explicit operator and principal permission",
            )
        if args.resume_session and owned_resume_session is not None:
            raise BridgeError(
                "agent_resume_unsupported", "A turn cannot resume two different sessions"
            )
        resume_session = args.resume_session
        qwen_proof = None
        if resume_session is not None:
            if config.kind == "codex":
                owned_resume_session = resume_session
            elif config.kind in {"grok_acp", "opencode_http", "opencode_http_v2"}:
                pass
            elif config.kind == "qwen_acp":
                guard = getattr(self, "qwen_session_guard", None)
                if not separate_managed or guard is None:
                    raise BridgeError("team_task_required", "Qwen resume needs sealed team proof")
                qwen_proof = guard(task, args)
            elif config.kind in {"opencode", "opencode_acp"}:
                raise BridgeError(
                    "agent_resume_unsupported",
                    "OpenCode CLI/ACP resume has no persisted session store in the "
                    "isolated profile",
                )
            else:
                raise BridgeError(
                    "agent_resume_unsupported",
                    "This adapter cannot resume a provider session",
                )
        if (owned_resume_session is not None or handoff_reply) and config.kind != "codex":
            raise BridgeError(
                "agent_resume_unsupported", "Owned workflow continuation requires Codex"
            )
        extra = {"owned_session_proof": qwen_proof} if qwen_proof else {}
        if config.kind == "groq_api":
            extra["budget_note"] = budget_note
        if owned_resume_session is not None or handoff_reply:
            extra.update(
                {"owned_resume_session": owned_resume_session, "handoff_reply": handoff_reply}
            )
        if event_turn:
            extra["event_turn"] = event_turn
        if team_turn and config.kind == "codex":
            extra["team_turn"] = True
        if resume_session is not None and config.kind in {
            "grok_acp",
            "opencode_acp",
            "opencode",
            "opencode_http",
            "opencode_http_v2",
            "qwen_acp",
        }:
            extra["resume_session"] = resume_session
        try:
            async with _active_turn_timeout(args.timeout):
                if full_access and config.kind in {
                    "opencode",
                    "gemini_cli",
                    "claude_code",
                    "copilot_cli",
                }:
                    if resume_session is not None:
                        raise BridgeError(
                            "agent_resume_unsupported",
                            "Full-access execution cannot resume a text session",
                        )
                    from kirabridge.agent_manager.full_access import FullAccessAdapter

                    return await FullAccessAdapter(
                        self.adapters[config.kind].terminal,
                        self.config._source_path,
                        principal.permission_level,
                    ).execute(task, args, config, principal.roots, running, progress)
                return await self.adapters[config.kind].execute(
                    task,
                    args,
                    config,
                    principal.roots,
                    running,
                    progress,
                    **extra,
                )
        except TimeoutError:
            raise UncertainExecution(
                "agent_timeout", "Agent completion could not be confirmed"
            ) from None
