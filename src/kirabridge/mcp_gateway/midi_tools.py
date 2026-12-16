"""MCP surface for the shared MIDI port catalog and permissioned sends."""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import Context
from mcp.types import ToolAnnotations

from kirabridge.bridge_core.models import TaskRequest


def register_midi_tools(server, bridge, identity, task_request, safe, read):
    @server.tool(annotations=read)
    def midi_ports(ctx: Context) -> dict[str, Any]:
        """List current local MIDI endpoints. Port indices are temporary observations."""

        def action():
            principal = identity(ctx)
            bridge.security.authorize(principal, "midi.ports")
            return {"ports": bridge.midi.ports()}

        return safe(action)

    send = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=True,
        idempotentHint=False,
        openWorldHint=True,
    )

    @server.tool(annotations=send)
    async def midi_send(
        port_index: int,
        port_name: str,
        data: list[int],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
    ) -> dict[str, Any]:
        """Send one MIDI channel message to the exact freshly listed endpoint.

        This submits a permissioned task. `sent` confirms transport only, not a device
        response or effect. If the task is pending/unknown, inspect the same task and do
        not replay with another task ID. SysEx and running status are not accepted.
        """
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.send",
                arguments={"port_index": port_index, "port_name": port_name, "data": data},
            ),
            ctx,
        )
