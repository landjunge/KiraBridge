"""Built-in MCP read surface for Logic, independent of the desktop and DAW runtime.

Importing or registering this module performs no catalog scan or Logic discovery.
The gateway supplies authentication, the scoped file-read policy, and annotations.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from mcp.server.fastmcp import Context

from kirabridge.bridge_core.models import BridgeError

if TYPE_CHECKING:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    from kirabridge.filesystem_manager import PathScope


def register_logic_read_tools(
    server: FastMCP,
    *,
    identity: Callable[[Context], str],
    read_scope: Callable[[str], PathScope],
    annotations: ToolAnnotations,
) -> None:
    @server.tool(annotations=annotations)
    async def logic_knowledge(
        ctx: Context, query: str = "", card_id: str = "", limit: int = 8, full: bool = False
    ) -> dict[str, Any]:
        """Start here for Logic Pro arrangement, sound design and production.

        Call without arguments for the short entry point. Use full=true to load the complete
        skill and overview.
        Search by musical goal (query), then read a selected card by card_id.
        Results distinguish documentation, confirmed Logic control, and listening. Choose the
        technique yourself and pass an explicit plan to logic_project_check.
        """
        from kirabridge.logicgen.knowledge import lookup

        identity(ctx)
        try:
            return await asyncio.to_thread(lookup, query, card_id, limit=limit, full=full)
        except (OSError, ValueError) as exc:
            return {"error": str(exc)}

    @server.tool(annotations=annotations)
    async def logic_library(
        ctx: Context,
        query: str = "",
        catalog_id: str = "",
        kind: str | None = None,
        family: str | None = None,
        samples: bool = False,
        limit: int = 20,
        status: bool = False,
        alternatives: bool = False,
    ) -> dict[str, Any]:
        """Search the local Apple Logic Sound Library catalog, or get one exact entry.

        query: compact hits (id, kind, name, family, articulation, key range, status, path).
        catalog_id: full entry with plug-in, preset refs, samples and missing files;
        samples=true lists the sample files the preset really references.
        status=true reports local Logic version/build, profile match and refresh state.
        kind=stock searches the exact bundled factory profile; kind=sound_pack searches
        Apple's local metadata for pack names or exact known member names. Pack offer,
        local checks and update evidence are independent and do not install anything.
        alternatives=true with catalog_id suggests local entries; never substitutes.
        apple_loop, midi_file,
        pattern, project_template and au_component search authorized local metadata.
        Load the kira-logic skill via logic_knowledge for production and arrangement.
        Facts only: you choose sounds yourself. Status found/resolved is file evidence;
        loaded_in_logic and audible_verified are only set after confirmation in Logic.
        """
        from kirabridge.logicgen import api

        actor = identity(ctx)
        try:
            scope = read_scope(actor)
        except BridgeError:
            scope = None

        def visible(path: str) -> bool:
            if scope is None:
                return False
            try:
                scope.split(path)
            except BridgeError:
                return False
            return True

        if status:
            return await asyncio.to_thread(api.catalog_status, restricted=True, nonblocking=True)
        if catalog_id:
            if samples:
                return await asyncio.to_thread(
                    api.catalog_samples, catalog_id, visible=visible, nonblocking=True
                )
            return await asyncio.to_thread(
                api.catalog_get,
                catalog_id,
                visible=visible,
                nonblocking=True,
                alternatives=alternatives,
                limit=limit,
            )
        return await asyncio.to_thread(
            api.catalog_search,
            query,
            kind,
            family,
            max(1, min(limit, 100)),
            visible=visible,
            nonblocking=True,
        )

    @server.tool(annotations=annotations)
    async def logic_plugin_controls(
        ctx: Context,
        plugin_id: str = "",
        query: str = "",
        kind: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        """Built-in Logic 12.2 instruments, MIDI and audio effects with their controls.

        Without plugin_id: list (kind instrument|midi_fx|audio_fx, query, paging).
        With plugin_id (e.g. logic:compressor): controls with unit, range, choices,
        dependencies, and separately documented / installed / KiraBridge readable,
        settable, confirmable. Controls marked missing or unverified are not usable.
        """
        from kirabridge.logicgen import plugin_controls

        identity(ctx)
        try:
            if plugin_id:
                return await asyncio.to_thread(plugin_controls.get_plugin, plugin_id)
            return await asyncio.to_thread(
                plugin_controls.list_plugins, kind, query, max(0, offset), max(1, min(limit, 100))
            )
        except (KeyError, ValueError) as exc:
            return {"error": str(exc)}
