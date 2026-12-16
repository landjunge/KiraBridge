"""Read-only production tools. File access is delegated to the authenticated gateway."""

import asyncio
import base64
import json

from .logic_analysis import analyze


async def file_bytes(read, path, limit):
    data = bytearray()
    identity = None
    while True:
        page = await read(
            {
                "operation": "file.read",
                "path": path,
                "encoding": "base64",
                "max_bytes": 65536,
                "offset": len(data),
                "expected_identity": identity,
            }
        )
        if "error" in page:
            raise ValueError(page["error"].get("message", "Read denied"))
        if page["size_observed"] > limit:
            raise ValueError("File exceeds size limit")
        identity = page["identity"]
        data.extend(base64.b64decode(page["data_base64"], validate=True))
        if page["eof"]:
            return bytes(data)
        if not page["bytes"] or len(data) >= limit:
            raise ValueError("Incomplete file")


async def meter(read, path):
    return await asyncio.to_thread(analyze, await file_bytes(read, path, 16777216))


async def catalog(read, path, search, offset):
    if offset < 0:
        raise ValueError("Negative offset")
    rows = json.loads(await file_bytes(read, path, 4194304))["plugins"]
    query = search.strip().casefold()
    exact = [r for r in rows if r["name"].casefold() == query]
    if exact:
        return {"matches": exact, "status": "Metadata only. Verify parameters in Logic."}
    hits = [
        {"name": r["name"], "source": r["source"], "parameters": len(r["parameters"])}
        for r in rows
        if query in r["name"].casefold() or any(query in p.casefold() for p in r["parameters"])
    ]
    return {"total": len(hits), "offset": offset, "matches": hits[offset : offset + 40]}
