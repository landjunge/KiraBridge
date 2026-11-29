"""Opt-in text-only Claude Agent SDK turns over the pinned upstream ACP v1 adapter."""

from __future__ import annotations

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from kirabridge.agent_manager.acp import ACPClient, session_config_option
from kirabridge.agent_manager.claude import text_only_prompt
from kirabridge.agent_manager.cli_support import cli_environment
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.filesystem_manager import PathScope
from kirabridge.platform_adapters import reap_process, spawn_process

CLAUDE_ACP_NAME = "@agentclientprotocol/claude-agent-acp"
CLAUDE_ACP_VERSION = "0.113.0"


class ClaudeACPAdapter:
    interface_version = "1"

    def __init__(self, terminal):
        self.terminal = terminal

    async def execute(self, task, args, config, roots, running, progress) -> dict:
        executable = Path(config.executable or "")
        if not executable.is_absolute():
            raise BridgeError("agent_config", "Claude ACP requires an absolute executable path")
        if config.bridge_tools or config.allow_local_tools or config.sandbox_mode != "read-only":
            raise BridgeError("agent_config", "Claude ACP requires a text-only profile")
        if config.api_key_env:
            raise BridgeError("agent_config", "Claude ACP uses the existing native sign-in")
        if args.local_tools or args.mcp_grants or args.mcp_operations or args.mcp_read_roots:
            raise BridgeError("agent_tools_denied", "Claude ACP does not expose tools")
        if args.resume_session:
            raise BridgeError("agent_resume_unsupported", "Claude ACP uses a fresh task session")
        with PathScope(roots).directory(args.cwd):
            pass

        env = cli_environment(config, self.terminal)
        env.update(CLAUDE_AGENT_ACP_PROTOCOL="v1", DISABLE_AUTOUPDATER="1")
        with TemporaryDirectory(prefix="kirabridge-claude-acp-") as workspace:
            cwd = str(Path(workspace).resolve())
            with PathScope([cwd]).directory(cwd) as fd:
                process = await spawn_process(
                    [str(executable)],
                    fd,
                    env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            client = ACPClient(process)

            async def permission(method, _params):
                if method == "session/request_permission":
                    return {"outcome": {"outcome": "cancelled"}}
                return None

            client.on_request = permission
            client.start()
            try:
                async with asyncio.timeout(args.timeout):
                    return await self._turn(client, args, config.model, cwd, running, progress)
            except TimeoutError:
                await client.cancel()
                raise UncertainExecution(
                    "agent_timeout", "Claude ACP completion could not be confirmed"
                ) from None
            finally:
                await client.aclose()
                await reap_process(process, census_timeout=2)

    @staticmethod
    async def _turn(client, args, model, cwd, running, progress):
        timeout = args.timeout
        agent = {"agent": args.agent, "adapter": "claude_acp"}
        await progress({**agent, "event": "process_spawned", "pid": client.process.pid})
        init = await client.request(
            "initialize", {"protocolVersion": 1, "clientCapabilities": {}}, timeout
        )
        if init.get("protocolVersion") != 1:
            raise BridgeError("agent_protocol", "Claude requires ACP v1")
        info = init.get("agentInfo")
        if not isinstance(info, dict) or info.get("name") != CLAUDE_ACP_NAME:
            raise BridgeError("agent_identity", "Unexpected Claude ACP agent")
        if info.get("version") != CLAUDE_ACP_VERSION:
            raise BridgeError("agent_version", f"Claude ACP requires {CLAUDE_ACP_VERSION}")
        await progress({**agent, "event": "acp_initialized", "version": CLAUDE_ACP_VERSION})

        # ACP never starts a login or supplies MCP servers. The upstream native
        # SDK can reuse its existing account, while the task owns only this cwd.
        options = [{"configId": "mode", "value": "default"}]
        if model:
            options.append({"configId": "model", "value": model})
        created = await client.request(
            "session/new",
            {
                "cwd": cwd,
                "mcpServers": [],
                "configOptions": options,
                "_meta": {
                    "claudeCode": {
                        "options": {
                            "allowDangerouslySkipPermissions": False,
                            "tools": [],
                            "settingSources": [],
                            "settings": {"disableAllHooks": True},
                            "strictMcpConfig": True,
                            "persistSession": False,
                            "promptSuggestions": False,
                            "extraArgs": {
                                "safe-mode": None,
                                "disable-slash-commands": None,
                                "no-chrome": None,
                            },
                        },
                    },
                },
            },
            timeout,
        )
        session = client.bind_session(created.get("sessionId"))
        modes = created.get("modes") or {}
        if modes.get("currentModeId") != "default":
            raise BridgeError("agent_tools_denied", "Claude ACP did not confirm manual permissions")
        selected = (session_config_option(created, "model") or {}).get("currentValue")
        if model and selected != model:
            raise BridgeError("agent_config", "Claude ACP did not select the configured model")

        binding = {**agent, "session_id": session, "version": CLAUDE_ACP_VERSION}
        await progress({**binding, "event": "session_created"})

        async def activity(kind):
            await running({**binding, "event": kind})

        # A session setup update must not supply text or activity for this prompt.
        client.begin_turn()
        client.on_activity = activity
        result = await client.request(
            "session/prompt",
            {
                "sessionId": session,
                "prompt": [{"type": "text", "text": text_only_prompt(args.prompt)}],
            },
            timeout,
        )
        stop = result.get("stopReason")
        if (
            not isinstance(stop, str)
            or not stop
            or (stop == "end_turn" and not client.text.strip())
        ):
            raise UncertainExecution("agent_unconfirmed", "Claude ACP did not confirm a text reply")
        return {
            "success": stop == "end_turn",
            "text": client.text,
            "final_message": client.text,
            "evidence": {
                **binding,
                "stop_reason": stop,
                "session_model_id": selected if isinstance(selected, str) else None,
                "local_tools_enabled": False,
                "mcp_servers_enabled": False,
                "output_truncated": client.truncated,
            },
            "scope": "agent_turn",
            "project_completion_verified": False,
        }
