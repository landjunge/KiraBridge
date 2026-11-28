"""OpenCode ACP adapter on the shared, reusable ACP client.

A fresh, isolated ``opencode acp`` process per task over stdio. The same bounded,
session-bound ACP client used by Grok is reused here; this adapter only supplies the
OpenCode command line, isolated profile and its own, stricter text-only policy.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import ExitStack

from kirabridge.agent_manager.acp import ACPClient, session_config_option
from kirabridge.agent_manager.opencode import _isolated_environment, _managed_configuration_present
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.platform_adapters import reap_process, spawn_process

_MODEL = re.compile(r"[a-z0-9][a-z0-9_-]{0,100}/[A-Za-z0-9][A-Za-z0-9._:/-]{0,240}")


def _model_available(option: dict, model: str) -> bool:
    choices = option.get("options")
    if not isinstance(choices, list):
        return False
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        group = choice.get("options")
        if isinstance(group, list):
            if any(isinstance(item, dict) and item.get("value") == model for item in group):
                return True
        elif choice.get("value") == model:
            return True
    return False


class OpenCodeACPAdapter:
    """ACP v1 text-only OpenCode turn; no local tools, no adopted interactive session."""

    interface_version = "1"

    def __init__(self, terminal):
        self.terminal = terminal

    async def execute(
        self, task, args, config, roots, running, progress, *, resume_session=None
    ) -> dict:
        if not config.executable:
            raise BridgeError("agent_config", "OpenCode executable must be configured explicitly")
        if not config.model or not _MODEL.fullmatch(config.model):
            raise BridgeError("agent_config", "OpenCode requires an explicit provider/model")
        if config.allow_local_tools and args.local_tools:
            raise BridgeError(
                "agent_capability", "OpenCode local tools require a separately verified sandbox"
            )
        if _managed_configuration_present():
            raise BridgeError(
                "agent_config",
                "Managed OpenCode configuration requires a separately verified profile",
            )

        session = None

        async def on_activity(kind):
            await running({"agent": args.agent, "session_id": session, "event": kind})

        async def on_request(method, params):
            # A text-only turn never grants permission; every request is refused.
            if method != "session/request_permission":
                return None
            return {"outcome": {"outcome": "cancelled"}}

        command = [config.executable, "acp"]
        with ExitStack() as stack:
            fd = stack.enter_context(PathScope(roots).directory(args.cwd))
            # The isolated XDG profile must stay on disk for the whole process
            # lifetime, so keep the context open until after reap_process().
            env, _workspace, _temporary_root = stack.enter_context(
                _isolated_environment(config, self.terminal)
            )
            process = await spawn_process(
                command,
                fd,
                env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                limit=1048576,
            )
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
                    if "cached_token" in methods:
                        await client.request(
                            "authenticate",
                            {"methodId": "cached_token", "_meta": {"headless": True}},
                            args.timeout,
                        )
                    if resume_session is not None:
                        session = client.bind_session(resume_session)
                        setup = await client.request(
                            "session/load",
                            {"sessionId": session, "cwd": args.cwd, "mcpServers": []},
                            args.timeout,
                        )
                        client.reset_text()
                        await progress(
                            {
                                "agent": args.agent,
                                "session_id": session,
                                "event": "session_resumed",
                            }
                        )
                    else:
                        setup = await client.request(
                            "session/new", {"cwd": args.cwd, "mcpServers": []}, args.timeout
                        )
                        session = client.bind_session(setup.get("sessionId"))
                        await progress(
                            {
                                "agent": args.agent,
                                "session_id": session,
                                "event": "session_created",
                            }
                        )
                    selected_model = await self._confirm_model(
                        client, setup, session, config.model, args.timeout
                    )
                    result = await client.request(
                        "session/prompt",
                        {"sessionId": session, "prompt": [{"type": "text", "text": args.prompt}]},
                        args.timeout,
                    )
                    stop = result.get("stopReason")
                    if not stop:
                        raise UncertainExecution(
                            "agent_unconfirmed", "OpenCode returned no stop reason"
                        )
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
                        "final_message": client.text,
                        "evidence": {
                            "agent": args.agent,
                            "adapter": "opencode_acp",
                            "session_id": session,
                            "session_resumed": resume_session is not None,
                            "stop_reason": stop,
                            "session_model_id": selected_model,
                            "local_tools_enabled": False,
                            "mcp_servers_enabled": False,
                            "output_truncated": client.truncated,
                        },
                        "scope": "agent_turn",
                        "project_completion_verified": False,
                    }
            except TimeoutError:
                await client.cancel()
                raise UncertainExecution(
                    "agent_interrupted", "OpenCode ACP execution cannot be confirmed"
                ) from None
            except (ValueError, OSError) as exc:
                raise UncertainExecution(
                    "agent_interrupted", "OpenCode ACP execution cannot be confirmed"
                ) from exc
            finally:
                await client.aclose()
                await reap_process(process)

    @staticmethod
    async def _confirm_model(client, setup, session, model, timeout):
        option = session_config_option(setup, "model")
        if option is None:
            # Earlier ACP versions returned the selected ID in the legacy models field.
            legacy = setup.get("models")
            if isinstance(legacy, dict) and legacy.get("currentModelId") == model:
                return model
            raise BridgeError(
                "agent_selection_unsupported", "OpenCode ACP cannot confirm the model"
            )
        if option.get("currentValue") != model:
            try:
                selection = await client.request(
                    "session/set_config_option",
                    {"sessionId": session, "configId": "model", "value": model},
                    timeout,
                )
            except UncertainExecution as exc:
                provider_error = getattr(exc, "provider_error", None) or {}
                if provider_error.get("rpc_code") != -32602:
                    raise
                error = BridgeError(
                    "agent_selection_unsupported", "OpenCode ACP rejected the model"
                )
                error.provider_error = provider_error
                raise error from exc
            option = session_config_option(selection, "model") or {}
        if option.get("currentValue") != model or not _model_available(option, model):
            raise BridgeError(
                "agent_selection_unsupported",
                "OpenCode ACP did not select a model in its available catalog",
            )
        return model
