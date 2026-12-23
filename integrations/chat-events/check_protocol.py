"""TEST ONLY: simulated host callback, actual SDK-2 stdio and existing MCP backend.

This entrypoint is never referenced by production profiles. It sends no webhooks.
"""

import argparse
import asyncio
import base64
import hmac
import json
import os
import time
from pathlib import Path

from mcp.server.stdio import stdio_server
from serve import load_config, make_server


class SimulatedHost:
    allowed_hosts = frozenset({"callbacks.example.test"})

    async def post(self, url, body, headers):
        value = json.loads(body)
        # Separate processes share a disposable TEST key only in the Debian probe.
        if key := os.environ.get("KB_TEST_WEBHOOK_KEY"):
            stamp = headers["webhook-timestamp"]
            message = headers["webhook-id"].encode() + b"." + stamp.encode() + b"." + body
            signature = hmac.digest(base64.b64decode(key, validate=True), message, "sha256")
            expected = "v1," + base64.b64encode(signature).decode()
            if abs(time.time() - int(stamp)) > 60 or not hmac.compare_digest(
                headers["webhook-signature"], expected
            ):
                return 401, b"{}"
            if value.get("type") != "verification" and (
                headers["webhook-id"] != value["eventId"]
                or headers["X-MCP-Subscription-Id"] != value["data"]["subscription_id"]
            ):
                return 400, b"{}"
        if value.get("type") == "verification":
            return 200, json.dumps({"challenge": value["challenge"]}).encode()
        return 200, b"{}"


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--principal", default="local")
    parser.add_argument("--state", required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--sender-only", action="store_true")
    modes.add_argument("--external-sender", action="store_true")
    args = parser.parse_args()
    server, _, lifecycle = await make_server(
        load_config(str(args.config)),
        args.principal,
        args.state,
        SimulatedHost.allowed_hosts,
        sender=SimulatedHost(),
        external_sender=args.external_sender,
    )
    if args.sender_only:
        async with lifecycle(server) as worker:
            await worker
        return
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
