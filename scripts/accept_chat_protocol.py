"""Isolated MCP-2 compatibility over stdio, a private socket, and an optional tunnel."""

import argparse
import asyncio
import contextlib
import json
import os
import secrets
import socket
import stat
import tempfile
from pathlib import Path

import httpx
from accept_chat_events import META, REPO, Wire, isolated_http

from kirabridge.bridge_core.bridge import Bridge
from kirabridge.bridge_core.config import Config, PrincipalConfig

# Cold interpreter and SDK startup on Intel Macs can exceed eight seconds.
# Separate startup from the shutdown bound and preserve all outcome checks.
STARTUP_TIMEOUT = 30
LEGACY, MODERN = "2025-11-25", "2026-07-28"
INITIALIZE = {
    "protocolVersion": LEGACY,
    "capabilities": {},
    "clientInfo": META["io.modelcontextprotocol/clientInfo"],
}


@contextlib.asynccontextmanager
async def owned(*argv, quiet=False):
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL if quiet else None,
    )
    try:
        yield process
    finally:
        if process.returncode is None:
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), 8)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise


async def wait_for(path, process):
    async with asyncio.timeout(STARTUP_TIMEOUT):
        while not path.exists():
            if process.returncode is not None:
                raise RuntimeError("Owned test process stopped before readiness")
            await asyncio.sleep(0.04)


def denial(result):
    return (
        result.get("structuredContent", {}).get("error", {}).get("code"),
        result.get("isError", False),
    )


async def stdio_cases(adapter, config, root):
    baseline = {}
    for mode in ("legacy", "modern", "interleaved"):
        wire = Wire(adapter, config, root / mode, legacy=mode == "legacy", principal="chatgpt")
        await wire.start()
        try:
            if mode == "legacy":
                initialized = await wire.rpc("initialize", INITIALIZE)
                assert initialized["protocolVersion"] == LEGACY
                wire.child.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                await wire.child.stdin.drain()
            else:
                assert MODERN in (await wire.rpc("server/discover"))["supportedVersions"]
                if mode == "interleaved":
                    wire.legacy = True
                    error = await wire.rpc("initialize", INITIALIZE, allow_error=True)
                    assert error["error"]["code"] == -32022
                    wire.legacy = False
            assert (await wire.rpc("events/list"))["events"]
            assert (await wire.call("bridge_health", {}))["structuredContent"]["dispatcher_active"]
            denied = denial(await wire.call("agent_inventory", {}))
            assert denied[0] == "forbidden"
            baseline[LEGACY if mode == "legacy" else MODERN] = denied
        finally:
            await wire.close()
    return baseline


async def http_case(client, url, baseline, *, label):
    async def request(method, version, params=None, *, session=None, notify=False):
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": version}
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            body["id"] = secrets.token_hex(12)
        if session:
            headers["Mcp-Session-Id"] = session
        if version == MODERN:
            headers["Mcp-Method"] = method
            if method == "tools/call":
                headers["Mcp-Name"] = params["name"]
            body["params"] = {**body["params"], "_meta": META}
        response = await client.post(url, headers=headers, json=body)
        if notify:
            assert response.status_code in {200, 202, 204}
            return None, response.headers
        assert response.status_code == 200, (label, method, response.status_code)
        return response.json()["result"], response.headers

    discovery, _ = await request("server/discover", MODERN)
    assert MODERN in discovery["supportedVersions"] and discovery["capabilities"]["events"] == {}
    modern_events, _ = await request("events/list", MODERN)
    initialized, headers = await request("initialize", LEGACY, INITIALIZE)
    session = headers["Mcp-Session-Id"]
    assert initialized["protocolVersion"] == LEGACY and initialized["capabilities"]["events"] == {}
    await request("notifications/initialized", LEGACY, session=session, notify=True)
    legacy_events, _ = await request("events/list", LEGACY, session=session)
    assert legacy_events["events"] == modern_events["events"]
    for version, binding in ((LEGACY, session), (MODERN, None)):
        result, _ = await request(
            "tools/call", version, {"name": "bridge_health", "arguments": {}}, session=binding
        )
        assert not result.get("isError") and result["structuredContent"]["dispatcher_active"]
        denied, _ = await request(
            "tools/call", version, {"name": "agent_inventory", "arguments": {}}, session=binding
        )
        assert denial(denied) == baseline[version], (label, version, denial(denied))
    print(f"{label} passed legacy/modern interleaving, Events parity, and principal authorization")


async def check_idle_socket(path, url):
    # A transparent reconnect would mask the old server-side five-second close.
    transport = httpx.AsyncHTTPTransport(
        uds=str(path), limits=httpx.Limits(max_connections=1, keepalive_expiry=30)
    )
    async with httpx.AsyncClient(transport=transport, trust_env=False, timeout=15) as client:
        stream = None
        for request_id in (1, 2):
            response = await client.post(
                url,
                headers={
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": MODERN,
                    "Mcp-Method": "tools/call",
                    "Mcp-Name": "bridge_health",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "tools/call",
                    "params": {"name": "bridge_health", "arguments": {}, "_meta": META},
                },
            )
            response.raise_for_status()
            payload = response.json()
            assert payload["id"] == request_id
            assert payload["result"]["structuredContent"]["dispatcher_active"]
            if stream is None:
                stream = response.extensions["network_stream"]
                assert stream is not None
                await asyncio.sleep(5.5)
            else:
                assert response.extensions["network_stream"] is stream, "idle socket was replaced"
    print("Private SDK2 socket survived 5.5s idle between two tools/call responses")


async def run(adapter, tunnel):
    with tempfile.TemporaryDirectory(prefix="kb-mcp-http-") as directory:
        root = Path(directory).resolve()
        token_env = "KIRABRIDGE_ISOLATED_HTTP_ACCEPTANCE_TOKEN"
        os.environ[token_env] = secrets.token_hex(32)
        config = Config(
            data_dir=str(root / "bridge"),
            principals={
                "chatgpt": PrincipalConfig(
                    approval_mode="automatic",
                    client_type="chatgpt",
                    roots=[str(root)],
                    token_env=token_env,
                    capabilities=["bridge.health", "task.read"],
                )
            },
        )
        bridge = Bridge(config)
        async with isolated_http(bridge) as backend:
            config_file = root / "fixture.toml"
            config_file.write_text(
                f"data_dir={json.dumps(config.data_dir)}\nport={config.port}\n"
                '[principals.chatgpt]\ncapabilities=["bridge.health","task.read"]\n'
                f'roots=[{json.dumps(str(root))}]\napproval_mode="automatic"\n'
                'client_type="chatgpt"\n'
                f'token_env="{token_env}"\n'
            )
            config_file.chmod(0o600)
            baseline = await stdio_cases(adapter, config_file, root)
            path = root / "m"
            local_url = "http://127.0.0.1:9080/mcp"  # Logical URL, no TCP listener.
            command = [
                adapter,
                str(REPO / "integrations/chat-events/serve.py"),
                "--principal",
                "chatgpt",
                "--config",
                str(config_file),
                "--state",
                str(root / "http-events"),
                "--external-sender",
                "--http-unix-socket",
                str(path),
            ]
            path.write_text("owned collision fixture")
            async with owned(*command, quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert path.read_text() == "owned collision fixture"
            path.unlink()

            unsafe = root / "shared"
            unsafe.mkdir()
            unsafe.chmod(0o755)
            async with owned(*command[:-1], str(unsafe / "m"), quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert not (unsafe / "m").exists()

            trusted = root / "trusted"
            trusted.mkdir(mode=0o700)
            alias = root / "aliased"
            alias.symlink_to(trusted, target_is_directory=True)
            async with owned(*command[:-1], str(alias / "m"), quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert not (trusted / "m").exists()

            writable = root / "writable-ancestor"
            writable.mkdir()
            writable.chmod(0o777)
            nested = writable / "private"
            nested.mkdir(mode=0o700)
            async with owned(*command[:-1], str(nested / "m"), quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert not (nested / "m").exists()

            foreign = [*command]
            foreign[foreign.index("--principal") + 1] = "local"
            async with owned(*foreign, quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) == 2
            assert not path.exists()

            # An interrupted O_EXCL left an empty owner record. Only restart
            # when the socket itself is absent.
            empty_owner = path.with_suffix(".owner")
            assert empty_owner.stat().st_size == 0
            async with owned(*command) as server:
                await wait_for(path, server)
                assert stat.S_IMODE(path.stat().st_mode) == 0o600
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(path)), trust_env=False, timeout=10
                ) as direct:
                    await http_case(direct, local_url, baseline, label="Private SDK2 socket")
                await check_idle_socket(path, local_url)
                if tunnel:
                    url_file = root / "tunnel.json"
                    async with owned(
                        tunnel,
                        "dev",
                        "proxy",
                        "--mcp-server-url",
                        f"url={local_url},channel=main,unix-socket={path}",
                        "--url-file",
                        str(url_file),
                        "--duration",
                        "45s",
                        quiet=True,
                    ) as proxy:
                        await wait_for(url_file, proxy)
                        url = json.loads(url_file.read_text())["mcp_url"]
                        async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
                            await http_case(client, url, baseline, label="Exact local tunnel")
                            assert (await client.post(backend, json={})).status_code == 401
            assert not path.exists(), "owned socket survives graceful SIGTERM"

            foreign_socket = root / "foreign-socket"
            with socket.socket(socket.AF_UNIX) as foreign_listener:
                foreign_listener.bind(str(foreign_socket))
                foreign_socket.chmod(0o600)
            foreign_identity = foreign_socket.stat()
            foreign_owner = foreign_socket.with_suffix(".owner")
            foreign_owner.touch(mode=0o600)
            owner_identity = foreign_owner.stat()
            async with owned(*command[:-1], str(foreign_socket), quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert os.path.samestat(foreign_identity, foreign_socket.stat())
            assert os.path.samestat(owner_identity, foreign_owner.stat())
            assert foreign_owner.read_bytes() == b""

            live_socket = root / "externally-live"
            with socket.socket(socket.AF_UNIX) as live_listener:
                live_listener.bind(str(live_socket))
                live_socket.chmod(0o600)
                live_listener.listen()
                identity = live_socket.stat()
                owner_record = live_socket.with_suffix(".owner")
                owner_record.write_text(
                    json.dumps(
                        {
                            "schema": 1,
                            "socket": [identity.st_dev, identity.st_ino, identity.st_ctime_ns],
                        }
                    )
                )
                owner_record.chmod(0o600)
                async with owned(*command[:-1], str(live_socket), quiet=True) as rejected:
                    assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
                assert os.path.samestat(identity, live_socket.stat())

            symlink_socket = root / "socket-symlink"
            symlink_socket.symlink_to(foreign_socket)
            async with owned(*command[:-1], str(symlink_socket), quiet=True) as rejected:
                assert await asyncio.wait_for(rejected.wait(), STARTUP_TIMEOUT) != 0
            assert symlink_socket.is_symlink()
            assert os.path.samestat(foreign_identity, foreign_socket.stat())

            async with owned(*command) as server:
                await wait_for(path, server)
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(path)), trust_env=False, timeout=10
                ) as direct:
                    await http_case(direct, local_url, baseline, label="Before forced crash")
                    active = path.stat()
                    async with owned(*command, quiet=True) as competing:
                        assert await asyncio.wait_for(competing.wait(), STARTUP_TIMEOUT) != 0
                    assert os.path.samestat(active, path.stat())
                server.kill()
                assert await asyncio.wait_for(server.wait(), 8) == -9
            assert os.path.samestat(active, path.stat()), "forced death must leave the socket"
            async with owned(*command) as server:
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(path)), trust_env=False, timeout=10
                ) as direct:
                    async with asyncio.timeout(STARTUP_TIMEOUT):
                        while True:
                            try:
                                response = await direct.get(local_url)
                                break
                            except httpx.ConnectError:
                                assert server.returncode is None
                                await asyncio.sleep(0.04)
                    assert response.status_code < 500
                    await http_case(direct, local_url, baseline, label="After forced crash")
                    restarted = path.stat()
                    assert (active.st_ino, active.st_ctime_ns) != (
                        restarted.st_ino,
                        restarted.st_ctime_ns,
                    )
            assert not path.exists()
            async with owned(*command) as server:
                await wait_for(path, server)
                async with httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(path)), trust_env=False, timeout=10
                ) as direct:
                    await http_case(
                        direct, local_url, baseline, label="Replacement cleanup fixture"
                    )
                path.rename(root / "displaced")
                path.write_text("different inode fixture")
            assert path.read_text() == "different inode fixture"
            assert bridge.store.db.execute("SELECT count(*) FROM tasks").fetchone()[0] == 0
        bridge.store.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter-python", required=True)
    parser.add_argument("--tunnel-client", help="Also verify the explicitly supplied tunnel client")
    args = parser.parse_args()
    asyncio.run(run(args.adapter_python, args.tunnel_client))
