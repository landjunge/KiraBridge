"""Synthetic local-only discovery/authorization benchmark; never touches the installed service.

Run with PYTHONPATH=src python tests/bench_operation_catalog.py
--label before --output /tmp/result.json.
All bridge state lives in a TemporaryDirectory. Only passive metadata is read
(no native worker, no terminal, no clipboard, no MCP network). The mailbox is
seeded synthetically; the read principal is not in team.auto_ack_on_observe,
so repeated inbox reads stay read-only.
"""

import argparse
import asyncio
import json
import math
import statistics
import tempfile
import time
from pathlib import Path

from kirabridge.bridge_core.bridge import INPUTS, Bridge
from kirabridge.bridge_core.config import Config, PrincipalConfig
from kirabridge.bridge_core.models import canonical
from kirabridge.mcp_gateway.server import create_server


def summary(values):
    ordered = sorted(values)
    return {
        "n": len(values),
        "p50_ms": statistics.median(values),
        "p95_ms": ordered[math.ceil(0.95 * len(ordered)) - 1],
        "min_ms": ordered[0],
        "max_ms": ordered[-1],
    }


def seed_mailbox(bridge, recipient, count):
    conversation = "bench-conversation"
    now = time.time()
    with bridge.store.transaction() as db:
        db.execute(
            "INSERT INTO conversations(id,party_a,party_b,created) VALUES(?,?,?,?)",
            (conversation, "bench-sender", recipient, now),
        )
        for index in range(count):
            db.execute(
                "INSERT INTO messages(id,conversation_id,position,sender,recipient,kind,body,"
                "idem,request_hash,depth,request_reply,created) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    f"bench-{index}",
                    conversation,
                    index,
                    "bench-sender",
                    recipient,
                    "note",
                    f"synthetic message {index}",
                    f"bench-idem-{index}",
                    "bench-hash",
                    0,
                    0,
                    now + index / 1000,
                ),
            )


async def measure(label, rounds=60, warmups=5, mailbox_messages=500):
    records = []
    with tempfile.TemporaryDirectory(prefix="kirabridge-catalog-bench-") as directory:
        directory = str(Path(directory).resolve())
        policy = PrincipalConfig(
            permission_level="full",
            approval_mode="automatic",
            capabilities=[
                *INPUTS,
                "bridge.health",
                "task.read",
                "task.cancel",
                "agent.inspect",
                "messages.observe",
            ],
            roots=[directory],
            executables=["/bin/echo"],
        )
        config = Config(
            data_dir=directory + "/state",
            principals={"local": policy},
        )
        config.visible_handoffs.enabled = False
        bridge = Bridge(config)
        try:
            seed_mailbox(bridge, "local", mailbox_messages)
            server = create_server(bridge, principal="local")
            catalog = server._tool_manager.get_tool("operation_catalog").fn
            epoch = server._tool_manager.get_tool("bridge_epoch").fn
            inbox = server._tool_manager.get_tool("team_messages").fn

            async def catalog_full():
                return await catalog(None)

            async def catalog_overview():
                return await catalog(None, overview=True)

            async def catalog_compact():
                return await catalog(
                    None,
                    operations=["file.read", "session.input", "terminal.visible"],
                    compact=True,
                )

            async def tools_list():
                return [tool.model_dump(mode="json") for tool in await server.list_tools()]

            async def epoch_call():
                return epoch(None)

            async def inbox_read():
                return inbox(None)

            def authorize_read():
                return bridge.security.authorize("local", "file.read")

            paths = (
                ("operation_catalog_full", catalog_full),
                ("operation_catalog_overview", catalog_overview),
                ("operation_catalog_compact_3", catalog_compact),
                ("tools_list", tools_list),
                ("bridge_epoch", epoch_call),
                ("team_messages_inbox", inbox_read),
                ("authorize_file_read", authorize_read),
            )
            for name, action in paths:
                for _ in range(warmups):
                    await action() if asyncio.iscoroutinefunction(action) else action()
                durations = []
                payload = None
                for _ in range(rounds):
                    started = time.perf_counter_ns()
                    result = await action() if asyncio.iscoroutinefunction(action) else action()
                    durations.append((time.perf_counter_ns() - started) / 1_000_000)
                    payload = result
                assert "error" not in payload, payload
                records.append(
                    {
                        "path": name,
                        "payload_bytes": len(canonical(payload).encode()),
                        "timings": summary(durations),
                    }
                )
        finally:
            bridge.store.close()
    return {
        "label": label,
        "scope": "synthetic temporary SQLite; direct stdio handler, no wire serialization",
        "cache": "warm same-process SQLite/OS; passive macOS metadata only",
        "percentiles": "P50 median, P95 nearest rank",
        "mailbox_messages": mailbox_messages,
        "records": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--rounds", type=int, default=60)
    args = parser.parse_args()
    result = asyncio.run(measure(args.label, rounds=args.rounds))
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
