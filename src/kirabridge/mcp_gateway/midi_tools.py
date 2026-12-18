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
    async def midi_router_enable(
        id: str, enabled: bool, task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Switch one saved route on or off without redefining it."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.router.enable",
                arguments={"id": id, "enabled": enabled},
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
        blocks: int = 1,
    ) -> dict[str, Any]:
        """Start or stop the virtual Mackie Control surface (default port "KiraBridge MCU").

        `blocks` (1-4) is the number of eight-fader blocks: one MCU plus up to three XT
        extensions, 32 faders without bank switching. Each block is its own port pair
        ("KiraBridge MCU", "KiraBridge MCU XT 1" ...); a further port "<name> Keys" carries
        learned keys. In Logic Pro add one Mackie Control and one Mackie Control XT per extra
        block and select the matching ports. The layout is saved and restored after a restart.
        """
        arguments: dict[str, Any] = {"action": action, "blocks": blocks}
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
        fader: int | None = None,
        block: int | None = None,
        position: float | None = None,
        delta: int | None = None,
    ) -> dict[str, Any]:
        """Operate the virtual MCU surface: press a button, move a fader, turn a V-Pot or jog.

        button takes `name` (play, stop, record, save, rec1, solo3, mute2, select1, shift,
        bank_left, ...) and optionally `block` for per-strip buttons of an XT block; fader
        takes `fader` 0-31 (32 is master) and `position` 0.0-1.0; vpot takes `fader` and a
        non-zero `delta`; jog takes `delta`. Fader numbers are global across blocks.
        `sent` confirms transport only; read `midi_mcu_state` for what Logic reported back.
        """
        arguments: dict[str, Any] = {"action": action}
        for key, value in (
            ("name", name),
            ("fader", fader),
            ("block", block),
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

    @server.tool(annotations=read)
    def midi_key_status(ctx: Context) -> dict[str, Any]:
        """List the virtual keys and the port learned keys are sent on."""

        def action():
            bridge.security.authorize(identity(ctx), "midi.key.status")
            return bridge.midi.key_status()

        return safe(action)

    @server.tool(annotations=write)
    async def midi_key_set(
        id: str,
        kind: Literal["mcu", "learn"],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        label: str = "",
        button: str | None = None,
    ) -> dict[str, Any]:
        """Create or replace a virtual key.

        kind `mcu` triggers an MCU function directly (`button`, for example `save`). Kind
        `learn` gets its own note on channel 16 of the keys port: in Logic Pro open the Key
        Commands window, choose the command (for example New Empty Project), click Learn New
        Assignment, then call `midi_key_press`. The note stays stable when the key is edited.
        """
        arguments: dict[str, Any] = {"id": id, "kind": kind, "label": label}
        if button is not None:
            arguments["button"] = button
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.key.set",
                arguments=arguments,
            ),
            ctx,
        )

    @server.tool(annotations=remove)
    async def midi_key_remove(
        id: str, task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Delete a virtual key. Logic keeps its learned assignment until you clear it there."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.key.remove",
                arguments={"id": id},
            ),
            ctx,
        )

    @server.tool(annotations=act)
    async def midi_key_press(
        id: str, task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Press a virtual key once. If Logic opens a dialog (for example a save dialog), that
        stays a separate decision: this tool never confirms or answers it."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.key.press",
                arguments={"id": id},
            ),
            ctx,
        )

    @server.tool(annotations=read)
    def midi_automation_status(ctx: Context) -> dict[str, Any]:
        """List stored fader curves and the state of the current or last pass."""

        def action():
            bridge.security.authorize(identity(ctx), "midi.automation.status")
            return bridge.midi.automation_status()

        return safe(action)

    @server.tool(annotations=write)
    async def midi_curve_set(
        name: str,
        points: list[list[float]],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        interpolation: Literal["linear", "step"] = "linear",
    ) -> dict[str, Any]:
        """Store a fader curve: `points` is [[time_ms, value 0.0-1.0], ...], strictly rising
        in time. A curve belongs to no fader; bind it to faders in `midi_automation_play`."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.automation.curve_set",
                arguments={
                    "name": name,
                    "points": [[int(t) if float(t).is_integer() else t, v] for t, v in points],
                    "interpolation": interpolation,
                },
            ),
            ctx,
        )

    @server.tool(annotations=remove)
    async def midi_curve_remove(
        name: str, task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Delete a stored curve."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.automation.curve_remove",
                arguments={"name": name},
            ),
            ctx,
        )

    @server.tool(annotations=act)
    async def midi_automation_play(
        runs: list[dict[str, Any]],
        task_id: str,
        idempotency_key: str,
        ctx: Context,
        rate_hz: int = 50,
        touch: bool = True,
    ) -> dict[str, Any]:
        """Play one pass that moves several faders on a shared timeline.

        `runs` is [{"fader": 0-31 or 32 for master, "curve": name, "offset_ms": 0}, ...];
        each fader may appear once. With `touch` (default) each fader is touched before and
        released after its curve, so Logic in Touch automation mode records the movement
        as an editable curve; put the track in Touch mode in Logic yourself. The tool returns
        when the pass has started; poll `midi_automation_status`, stop with
        `midi_automation_stop`. Moves are sent MIDI; check `midi_mcu_state` feedback to see
        what Logic reported back.
        """
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.automation.play",
                arguments={"runs": runs, "rate_hz": rate_hz, "touch": touch},
            ),
            ctx,
        )

    @server.tool(annotations=write)
    async def midi_automation_stop(
        task_id: str, idempotency_key: str, ctx: Context
    ) -> dict[str, Any]:
        """Stop the running pass and release every fader it still holds touched."""
        return await task_request(
            TaskRequest(
                task_id=task_id,
                idempotency_key=idempotency_key,
                operation="midi.automation.stop",
                arguments={},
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
