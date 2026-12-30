"""Read-only checks around the existing Notes adapter. Never reissue a move."""

import json

from .schema import digest


def _read(plan, operation, **values):
    # Reuse only the read companions declared by the very same card. The
    # adapter checks the operation and parameter names again before execution.
    (route,) = [
        r
        for action in plan["card"]["actions"]
        if action.get("effect") == "read"
        for r in action["routes"]
        if r.get("adapter") == "macos.notes" and r.get("operation") == operation
    ]
    reply = plan["script"].run(route, values)
    if reply.get("accepted") is not True:
        raise ValueError("unavailable companion")
    return reply["value"]


def _folder(note):
    path = note["ref"]
    if not path.startswith("kbref:"):
        raise ValueError("missing object path")
    folder, child = json.loads(path[6:])
    if folder["class"] != "folder" or child != {"class": "note", "id": note["note"]}:
        raise ValueError("unexpected path")
    return folder["id"]


def snapshot(plan, note):
    """Retain a digest only. Missing, truncated or ambiguous reads cannot confirm a move."""
    try:
        row = _read(plan, "read", note=note)
        if (
            row["truncated"] is not False
            or not isinstance(row["text"], str)
            or not row["note"]
            or note not in (row["note"], row["title"])
        ):
            return None
        source = _folder(row)
        folders = _read(plan, "folders")
        (origin,) = [f for f in folders if f["folder"] == source]
        target = plan["values"]["folder"]
        (dest,) = [
            f for f in folders if target in (f["folder"], f["name"], f"{f['account']}/{f['name']}")
        ]
        if not origin["account"] or origin["account"] != dest["account"]:
            return None
        (account,) = [
            a["account"] for a in _read(plan, "accounts") if a["name"] == origin["account"]
        ]
        if not account or not dest["folder"]:
            return None
        content = digest([account, row["note"], row["title"], row["text"], row["attachments"]])
        return row["note"], source, dest["folder"], content
    except Exception:
        # Failure of an optional observation must not change the execution outcome.
        return None


def confirmed(plan, before, reply):
    if not before or reply.get("verification") != "readback":
        return False
    note, source, destination, content = before
    try:
        if (
            source == destination
            or reply["value"]["note"] != note
            or _folder(reply["value"]) != destination
        ):
            return False
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        return False
    # The driver already checks absence from the origin. Read again using the
    # stable ID, never by title or by a reference relative to the old folder.
    return snapshot(plan, note) == (note, destination, destination, content)
