"""KirOS as a worker CLI (agent kind ``kiros``): one ``kiros worker`` run per task.

The prompt goes to stdin, never into argv. KirOS answers with JSON lines and ends
with exactly one ``result`` line. Tools follow the existing grant: KirOS gets its
file and command tools only when Core already allowed ``local_tools`` for this task;
otherwise the run is text only. Nothing is retried after the process started.
"""

from __future__ import annotations

import json

from kirabridge.agent_manager.cli_support import BoundedText, cli_environment
from kirabridge.bridge_core.models import BridgeError, TerminalInput, UncertainExecution
from kirabridge.filesystem_manager import PathScope

KIROS_WORKER_PROTOCOL = "1"


class KirosAdapter:
    interface_version = "1"

    def __init__(self, terminal):
        self.terminal = terminal

    async def execute(self, task, args, config, roots, running, progress) -> dict:
        if not config.executable:
            raise BridgeError("agent_config", "KirOS executable must be explicit")
        if args.mcp_grants or args.mcp_operations or args.mcp_read_roots:
            raise BridgeError("agent_tools_denied", "KirOS workers use their own tool grant")
        with PathScope(roots).directory(args.cwd):
            pass

        started = False
        final = None
        output = BoundedText()

        async def mark_running(event):
            nonlocal started
            if not started:
                started = True
                await running({"agent": args.agent, "event": event})

        async def event(line):
            nonlocal final
            try:
                value = json.loads(line)
            except ValueError:
                return
            if not isinstance(value, dict) or value.get("kiros_worker") != KIROS_WORKER_PROTOCOL:
                return
            kind = value.get("type")
            if kind == "started":
                await mark_running("worker_started")
            elif kind == "result":
                if final is not None:
                    raise UncertainExecution("agent_protocol", "Duplicate KirOS result")
                if not isinstance(value.get("success"), bool) or not isinstance(
                    value.get("text"), str
                ):
                    raise UncertainExecution("agent_protocol", "Invalid KirOS result")
                final = value
                await mark_running("native_result_observed")
                output.append(value["text"])

        command = [config.executable, "worker", "--json"]
        if config.model:
            command += ["--model", config.model]
        if args.local_tools:
            command += ["--tools", "--auto-approve"]

        async def spawned(evidence):
            await progress({"agent": args.agent, **evidence})

        result = await self.terminal.execute(
            task["id"],
            task["principal"],
            TerminalInput(argv=command, cwd=args.cwd, timeout=args.timeout),
            roots,
            [config.executable],
            spawned,
            env=cli_environment(config, self.terminal),
            stdin=args.prompt.encode("utf-8"),
            line_callback=event,
        )
        if result["timed_out"] or result.get("terminated"):
            raise UncertainExecution("agent_timeout", "KirOS was interrupted; outcome is unknown")
        if final is None:
            raise UncertainExecution("agent_unconfirmed", "No KirOS worker result received")
        success = final["success"] and result["exit_code"] == 0
        evidence = {
            "agent": args.agent,
            "adapter": "kiros",
            "native_result_received": True,
            "exit_code": result["exit_code"],
            "timed_out": False,
            "local_tools_enabled": bool(args.local_tools),
            "mcp_servers_enabled": False,
            "output_truncated": output.truncated,
        }
        for key in ("model", "prompt_tokens", "completion_tokens", "reported_cost_usd", "error"):
            if isinstance(final.get(key), (str, int)) and not isinstance(final.get(key), bool):
                evidence[key] = final[key]
        return {
            "success": success,
            "text": output.text if success else "",
            "final_message": output.text if success else "",
            "evidence": evidence,
            "scope": "model_turn",
            "project_completion_verified": False,
        }
