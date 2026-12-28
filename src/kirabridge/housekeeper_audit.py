"""One local, read-only ThreadDesk metadata check in the family-link process."""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
from pathlib import Path

from kirabridge.bridge_core.config import load_config
from kirabridge.bridge_core.models import digest
from kirabridge.permissions import decision
from kirabridge.roles import profiles
from kirabridge.threaddesk_dynamic import _read_tool
from kirabridge.threaddesk_manager import ThreadDeskManager

_TOOL = "td_worker__context"
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PROMPT = (
    "Prüfe als Hausmeister nur die Metadaten des beauftragten ThreadDesk-Threads. "
    "Melde offene Metadatenkonflikte sowie Projekt- und Spiegelzuordnung. "
    "Gib keine Inhalte aus und ändere nichts."
)


async def _context(config, thread_id):
    settings = config.threaddesk
    if (
        not settings.enabled
        or not (settings.dynamic_read_proxy or settings.dynamic_tool_proxy)
        or not decision(config, "local", "threaddesk.read")["automatic"]
    ):
        raise ValueError("Keine automatische ThreadDesk-Lesefreigabe.")
    manager = ThreadDeskManager(config)
    try:
        await manager.connect()
        tools = [t for t in await manager.read_operation_catalog() if t.name == _TOOL]
        if len(tools) != 1 or not _read_tool(tools[0]):
            raise ValueError("ThreadDesk-Lesevertrag fehlt.")
        # ThreadDesk workspace_identity binds this command to the configured path.
        path = str(Path(settings.workspace).expanduser().resolve(strict=True))
        workspace = "ws-" + hashlib.sha256(path.encode()).hexdigest()[:32]
        args = {"workspace_id": workspace, "arguments": {"id": thread_id}}
        response = await manager.pool.call(
            "threaddesk", _TOOL, args, meta=manager.authentication_meta("local", _TOOL, args)
        )
        ok, envelope = manager.decode(response, mutation=False, verified_read_tool=_TOOL)
        if (
            not ok
            or envelope["schema"] != "threaddesk.command-result.v1"
            or envelope["workspace_id"] != workspace
            or envelope["command"] != "worker.context"
            or envelope["next_offset"] is not None
            or envelope["result_digest"] != digest(envelope["result"])
            or envelope["result"]["workspace_id"] != workspace
            or envelope["result"]["id"] != thread_id
        ):
            raise ValueError("ThreadDesk-Auftrag nicht bestätigt.")
        return envelope["result"]
    finally:
        await manager.close()


def _finding(data):
    count = data["metadata_conflict_count"]
    if type(count) is not int or count < 0:
        raise ValueError
    for key in ("project_id", "mirror_id"):
        if data[key] is not None and not _ID.fullmatch(data[key]):
            raise ValueError
    conflicts = f"Offene Metadatenkonflikte: {count}."
    project = "Projekt zugeordnet." if data["project_id"] else "Keine Projektzuordnung."
    mirror = "Spiegel hinterlegt." if data["mirror_id"] else "Kein ausgehender Spiegel."
    return f"{conflicts} {project} {mirror}"


def audit(thread_id: str, *, config=None) -> dict:
    """Return bounded evidence, never a session assignment, prompt input or thread text."""
    if not isinstance(thread_id, str) or not _ID.fullmatch(thread_id):
        raise ValueError("Ungültige Thread-ID.")
    try:
        profile = next(item for item in profiles() if item["id"] == "housekeeper")
        if "inspect_authorized_sources" not in profile["tasks"]:
            raise ValueError
        data = asyncio.run(_context(load_config() if config is None else config, thread_id))
        if type(data["revision"]) is not int or data["revision"] < 0:
            raise ValueError
        return {
            "status": "ok",
            "role": profile["id"],
            "prompt": _PROMPT,
            "thread_id": thread_id,
            "revision": data["revision"],
            "finding": _finding(data),
            "pid": os.getpid(),
        }
    except Exception:
        # Keep peer errors, paths and validation inputs out of the family-link response.
        raise ValueError("ThreadDesk-Auftrag konnte nicht sicher gelesen werden.") from None
