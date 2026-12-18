"""MCP surface for the MIDI port catalog, permissioned sends, router and MCU surface."""

from __future__ import annotations

from typing import Any, Literal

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

    @server.tool(annotations=read)
    def midi_router_status(ctx: Context) -> dict[str, Any]:
        """Show router rules with counters, open ports and any port problems."""

        def action():
            bridge.security.authorize(identity(ctx), "midi.router.status")
            return bridge.midi.router_status()

        return safe(action)

    @server.tool(annotations=read)
    def midi_mcu_state(ctx: Context) -> dict[str, Any]:
        """Show the virtual MCU surface as the host last set it: faders, LEDs, display."""

        def action():
            bridge.security.authorize(identity(ctx), "midi.mcu.status")
            return bridge.midi.mcu_status()

        return safe(action)

    write = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True
    )

    @server.tool(annotations=write)
    async def midi_router_set(
        id: str,
        source: str,
        target: str,
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        enabled: bool = True,
        kinds: list[str] | None = None,
        channels: list[int] | None = None,
        to_channel: int | None = None,
        transpose: int = 0,
        note_low: int = 0,
        note_high: int = 127,
        cc_numbers: list[int] | None = None,
    ) -> dict[str, Any]:
        """Create or replace one route from an input port to an output port.

        `source` and `target` are exact port names from `midi_ports` (an input and an
        output). `kinds` is a subset of note, poly_pressure, cc, program, pressure,
        pitch_bend, sysex (default: all but sysex). `channels` (1-16) filters, `to_channel`
        rewrites the channel, `transpose` shifts notes, `cc_numbers` filters controllers.
        The route is saved and restored after a bridge restart. Do not route an output
        back into its own source: the router does not detect feedback loops.
        """
        arguments = {
            "id": id,
            "source": source,
            "target": target,
            "enabled": enabled,
            "transpose": transpose,
            "note_low": note_low,
            "note_high": note_high,
        }
        for key, value in (
            ("kinds", kinds),
            ("channels", channels),
            ("to_channel", to_channel),
            ("cc_numbers", cc_numbers),
        ):
            if value is not None:
                arguments[key] = value
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.router.set",
                arguments=arguments,
            ),
            ctx,
        )

    remove = ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
    )

    @server.tool(annotations=remove)
    async def midi_router_remove(
        id: str, task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Delete one saved route and release the ports no other route uses."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.router.remove",
                arguments={"id": id},
            ),
            ctx,
        )

    @server.tool(annotations=write)
    async def midi_router_rescan(
        task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Close and reopen every router port, for example after a device was replugged."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.router.rescan",
                arguments={},
            ),
            ctx,
        )

    @server.tool(annotations=write)
    async def midi_mcu_control(
        action: Literal["start", "stop"],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Start or stop the virtual Mackie Control surface (default port "KiraBridge MCU").

        Starting publishes one MIDI source and one destination with that name. In Logic Pro
        add a Mackie Control surface and select them as its input and output. The setting
        is saved and restored after a bridge restart.
        """
        arguments: dict[str, Any] = {"action": action}
        if name is not None:
            arguments["name"] = name
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.mcu.control",
                arguments=arguments,
            ),
            ctx,
        )

    act = ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=True
    )

    @server.tool(annotations=act)
    async def midi_mcu_act(
        action: Literal["button", "fader", "vpot", "jog"],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        name: str | None = None,
        strip: int | None = None,
        position: float | None = None,
        delta: int | None = None,
    ) -> dict[str, Any]:
        """Operate the virtual MCU surface: press a button, move a fader, turn a V-Pot or jog.

        button takes `name` (play, stop, record, rewind, rec1, solo3, mute2, select1, shift,
        bank_left, ...); fader takes `strip` 0-7 (8 is master) and `position` 0.0-1.0;
        vpot takes `strip` 0-7 and a non-zero `delta`; jog takes `delta`. `sent` confirms
        transport only; read `midi_mcu_state` to see whether the host reacted.
        """
        arguments: dict[str, Any] = {"action": action}
        for key, value in (
            ("name", name),
            ("strip", strip),
            ("position", position),
            ("delta", delta),
        ):
            if value is not None:
                arguments[key] = value
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.mcu.act",
                arguments=arguments,
            ),
            ctx,
        )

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
