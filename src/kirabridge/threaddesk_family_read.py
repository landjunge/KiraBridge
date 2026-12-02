"""Use the existing authorized peer for the limited desktop ThreadDesk workspace."""

import re

from kirabridge.bridge_core.models import BridgeError
from kirabridge.threaddesk_dynamic import read

_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_SNAPSHOT = re.compile(r"[a-f0-9]{64}")
_PAGE_SIZE = 12


def _request(resource, query):
    fields = {
        "collection": {"slot", "offset", "workspace_id", "snapshot"},
        "links": {"kind", "id", "offset", "workspace_id", "snapshot"},
        "document": {"id", "board", "offset", "workspace_id"},
    }
    if resource not in fields:
        raise BridgeError("not_found", "Unknown ThreadDesk workspace view")
    if set(query) - fields[resource]:
        raise BridgeError("invalid_request", "Unsupported workspace query")
    offset = query.get("offset", "0")
    workspace = query.get("workspace_id")
    identity = query.get("id")
    snapshot = query.get("snapshot")
    if (
        not re.fullmatch(r"[0-9]{1,6}", offset)
        or int(offset) > 100_000
        or (workspace is not None and not _ID.fullmatch(workspace))
        or (snapshot is not None and not _SNAPSHOT.fullmatch(snapshot))
        or (resource != "collection" and (not workspace or not _ID.fullmatch(identity or "")))
        or (resource == "collection" and int(offset) and not workspace)
        or (resource == "collection" and query.get("slot") not in {"K1", "K2", "K3"})
        or (resource == "links" and query.get("kind") not in {"thread", "node", "file"})
        or (resource == "document" and query.get("board") not in {"true", "false"})
    ):
        raise BridgeError("invalid_request", "Invalid workspace selection or cursor")
    page = {"limit": _PAGE_SIZE, "offset": int(offset)}
    if snapshot is not None:
        page["snapshot"] = snapshot
    return page


async def family_read(bridge, resource, query):
    page = _request(resource, query)

    async def peer(name, args):
        response = await read(bridge, "local", name, args)
        value = response.get("value")
        if response.get("success") is not True or not isinstance(value, dict):
            raise BridgeError("threaddesk_family_unavailable", "ThreadDesk view is unavailable")
        return value

    catalog = await peer("command_catalog", {"limit": 1})
    workspace = catalog.get("workspace_id")
    if (
        catalog.get("schema") != "threaddesk.command-catalog.v1"
        or not isinstance(workspace, str)
        or not _ID.fullmatch(workspace)
    ):
        raise BridgeError("threaddesk_family_unavailable", "ThreadDesk identity is unavailable")
    if query.get("workspace_id", workspace) != workspace:
        raise BridgeError("threaddesk_family_source_changed", "Reload the marked collection")

    async def scoped(name, command, arguments):
        result = await peer(name, {"workspace_id": workspace, "arguments": arguments})
        if result.get("workspace_id") != workspace or result.get("command") != command:
            raise BridgeError("threaddesk_family_source_changed", "ThreadDesk response changed")
        data = result.get("result")
        if not isinstance(data, dict):
            raise BridgeError("threaddesk_family_unavailable", "ThreadDesk page is unavailable")
        return data

    if resource == "collection":
        data = await scoped(
            "td_family__workspace__list", "family.workspace.list", {**page, "slot": query["slot"]}
        )
    elif resource == "links":
        data = await scoped(
            "td_family__links__list",
            "family.links.list",
            {**page, "kind": query["kind"], "id": query["id"]},
        )
    else:
        # This existing legacy reader binds the object but not the workspace on
        # the wire. Confirm the peer identity again before revealing its content.
        identity = query["id"]
        details = await peer("get_thread", {"id": identity, "max_chars": 6000})
        if (
            details.get("id") != identity
            or (await peer("command_catalog", {"limit": 1})).get("workspace_id") != workspace
        ):
            raise BridgeError("threaddesk_family_source_changed", "ThreadDesk source changed")
        result = {
            "workspace_id": workspace,
            "title": _text(details, "title", 512),
            "description": _text(details, "description", 2000),
            "notes": _text(details, "notes", 6500),
            "entries": [],
            "next_offset": None,
        }
        if query["board"] == "true":
            data = await scoped(
                "td_whiteboard__list",
                "whiteboard.list",
                {**page, "limit": 5, "id": identity},
            )
            result.update(
                entries=[{"content": _text(entry, "content", 8000)} for entry in _items(data, 5)],
                next_offset=_next(data, page["offset"]),
            )
        return result
    snapshot = data.get("snapshot")
    if not isinstance(snapshot, str) or not _SNAPSHOT.fullmatch(snapshot):
        raise BridgeError(
            "threaddesk_family_unavailable", "ThreadDesk page identity is unavailable"
        )
    if query.get("snapshot", snapshot) != snapshot:
        raise BridgeError("threaddesk_family_source_changed", "Reload the marked collection")
    return {
        "workspace_id": workspace,
        "items": [_row(item, resource == "links") for item in _items(data, _PAGE_SIZE)],
        "total": data.get("total"),
        "next_offset": _next(data, page["offset"]),
        "snapshot": snapshot,
    }


def _text(data, key, limit):
    value = data.get(key)
    return value[:limit] if isinstance(value, str) else ""


def _items(data, count):
    items = data.get("items")
    if (
        not isinstance(items, list)
        or len(items) > count
        or any(not isinstance(item, dict) for item in items)
    ):
        raise BridgeError("threaddesk_family_unavailable", "ThreadDesk page is unavailable")
    return items


def _next(data, offset):
    cursor = data.get("next_offset")
    if cursor is not None and (type(cursor) is not int or not offset < cursor <= 100_000):
        raise BridgeError("threaddesk_family_unavailable", "ThreadDesk cursor is unavailable")
    return cursor


def _row(source, link):
    data = source.get("target") if link else source
    if not isinstance(data, dict):
        raise BridgeError("threaddesk_family_unavailable", "ThreadDesk target is unavailable")
    identity = _text(data, "id", 129)
    kind = _text(data, "kind", 16)
    if not _ID.fullmatch(identity) or kind not in {"thread", "node", "file"}:
        raise BridgeError("threaddesk_family_unavailable", "ThreadDesk object is unavailable")
    target = {
        "id": identity,
        "kind": kind,
        "title": _text(data, "title", 512),
        "status": _text(data, "status", 64),
        "node_kind": _text(data, "node_kind", 64),
        "board": data.get("board") is True,
    }
    if not link:
        return target
    return {
        "relation": _text(source, "relation", 64),
        "direction": _text(source, "direction", 16),
        "target": target,
    }
