"""A stopped loopback core must not turn idle stdio monitors into SQLite writers."""

import asyncio
import json
import socket
from contextlib import asynccontextmanager

import pytest
import uvicorn
from mcp.server.fastmcp import FastMCP

from kirabridge.audit_manager import verify
from kirabridge.bridge_core.models import BridgeError
from kirabridge.diagnostics import AuditObserver
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.mcp_gateway.proxy import DaemonConnection


@asynccontextmanager
async def daemon(config, calls, generation):
    server = FastMCP("fixture", stateless_http=True, json_response=True)

    @server.tool()
    def bridge_epoch() -> dict:
        calls.append(("health", generation))
        return {
            "version": "fixture",
            "dispatcher_active": True,
            "discovery": {"revision": generation, "instance_id": generation},
        }

    @server.tool()
    def write_once(task_id: str) -> dict:
        calls.append(("write", task_id))
        return {"ok": True}

    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0 if generation == "old" else config.port))
        config.port = sock.getsockname()[1]
        app = uvicorn.Server(
            uvicorn.Config(server.streamable_http_app(), log_level="critical", access_log=False)
        )
        task = asyncio.create_task(app.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not app.started:
                    if task.done():
                        await task
                    await asyncio.sleep(0.01)
            yield
        finally:
            app.should_exit = True
            await asyncio.wait_for(task, 10)


def snapshot(config):
    return {
        p.name: (p.stat().st_mtime_ns, p.read_bytes())
        for p in config.state_path.glob("bridge.sqlite3*")
    }


def phases(bridge):
    return [
        json.loads(row[0])["phase"]
        for row in bridge.store.db.execute(
            "SELECT metadata FROM audit WHERE kind='diagnostic.connection' ORDER BY seq"
        )
    ]


@pytest.mark.parametrize("explicit", [False, True])
async def test_down_core_is_quiet_then_recovers_without_replay(config, bridge, explicit):
    config.host = "127.0.0.1"
    observer = AuditObserver(config, "local", bridge.runtime)
    calls = []
    async with MCPClientPool(observer=observer, call_timeout=3) as pool:
        async with daemon(config, calls, "old"):
            endpoint = Peer("daemon", url=f"http://127.0.0.1:{config.port}/mcp")
            await pool.connect(endpoint)
            proxy = DaemonConnection(pool, endpoint)
            await proxy.poll_background(config)
            await proxy.call_tool("write_once", {"task_id": "original"})
            assert observer.store is not None
        # First failed health call or transport EOF remains auditable.
        try:
            await proxy.poll_background(config)
        except BridgeError:
            pass
        await proxy.poll_background(config)
        assert observer.store is None
        failure = phases(bridge)
        assert {"connection.interrupted", "connection.closed", "call.outcome_unknown"} & set(
            failure
        )
        before = snapshot(config)
        assert {"bridge.sqlite3", "bridge.sqlite3-wal", "bridge.sqlite3-shm"} <= before.keys()
        for _ in range(5):
            await proxy.poll_background(config)
        assert snapshot(config) == before
        if explicit:
            # Explicit calls still fail visibly and retain their diagnostics.
            with pytest.raises(BridgeError):
                await proxy.call_tool("write_once", {"task_id": "offline"})
            assert len(phases(bridge)) > len(failure)
            await proxy.poll_background(config)
            assert observer.store is None
        async with daemon(config, calls, "new"):
            await proxy.poll_background(config)
            assert observer.store is not None
            assert calls == [("health", "old"), ("write", "original"), ("health", "new")]
        assert observer.dropped == 0
    assert phases(bridge).count("connection.ready") == 2
    assert verify(bridge.store)["valid"]


async def test_stdio_monitor_survives_stop_and_resumes_on_its_own(config, tmp_path):
    """Exercise the actual connect loop, including the idle interval without a user call."""
    import sys
    from pathlib import Path

    calls = []
    config.host = "127.0.0.1"
    path = tmp_path / "client.toml"
    async with MCPClientPool(call_timeout=15) as pool:
        async with daemon(config, calls, "old"):
            path.write_text(
                f"port={config.port}\n"
                f"data_dir={json.dumps(str(config.state_path))}\n"
                '[principals.local]\ntoken_env="FIXTURE_TOKEN"\n'
            )
            client = Peer(
                "proxy",
                command=sys.executable,
                args=("-m", "kirabridge.cli", "--config", str(path), "connect"),
                env={
                    "FIXTURE_TOKEN": "fixture-" + "x" * 40,
                    "HOME": str(tmp_path),
                    "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
            )
            await pool.connect(client)
            await pool.sessions["proxy"].list_tools()
            async with asyncio.timeout(10):
                while ("health", "old") not in calls:
                    await asyncio.sleep(0.1)
            owner = pool.owners["proxy"]
        # The only SQLite user in this fixture is the client. Closing its
        # own last handle checkpoints the WAL, unlike the shared-store case.
        async with asyncio.timeout(15):
            while (config.state_path / "bridge.sqlite3-wal").exists():
                await asyncio.sleep(0.1)
        before = snapshot(config)
        assert "bridge.sqlite3" in before
        await asyncio.sleep(2.2)
        assert snapshot(config) == before
        async with daemon(config, calls, "new"):
            async with asyncio.timeout(10):
                while ("health", "new") not in calls:
                    await asyncio.sleep(0.1)
            assert pool.owners["proxy"] is owner and not owner.done()
