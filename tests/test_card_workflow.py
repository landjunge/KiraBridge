"""Authenticated local HTTP and the same schema validation as the ChatGPT proxy."""

# ruff: noqa: F811
import asyncio
from contextlib import asynccontextmanager

import pytest
from pydantic import ValidationError
from test_finder_transport import finder_http, getter, http_bridge  # noqa: F401

from kirabridge.appcards import execute, runtime
from kirabridge.mcp_gateway import card_workflow as flow
from kirabridge.mcp_gateway.client import MCPClientPool, Peer
from kirabridge.mcp_gateway.proxy import DaemonConnection
from kirabridge.mcp_gateway.proxy_contract import CARD_INSTRUCTIONS, PROXY_INSTRUCTIONS
from kirabridge.mcp_gateway.server import create_server

CARD = "macos.com.apple.finder"


def order(target, count, *, parallel=False):
    steps = []
    for i in range(count):
        raw = getter(i, target)
        args = raw["arguments"]
        steps.append(
            dict(
                task_id=raw["task_id"],
                idempotency_key=raw["idempotency_key"],
                params=args["params"],
                action_id=args["action_id"],
                independent=parallel,
            )
        )
    return dict(card_id=CARD, package_sha256=runtime.find(CARD)["sha256"], steps=steps)


@pytest.fixture
async def remote(finder_http, http_bridge):
    _, bridge, target, calls = finder_http
    async with MCPClientPool() as pool:
        conn = DaemonConnection(
            pool, Peer("card", url=http_bridge[1], token="local-test-" + "a" * 40)
        )

        async def submit(payload):
            result = await conn.call_tool("appcard_batch", {"order": payload})
            assert not result.isError, result.content
            return result.structuredContent

        yield conn, submit, bridge, target, calls


async def test_contract_in_server_proxy_and_discovery(remote):
    conn, _, bridge, target, calls = remote
    assert CARD_INSTRUCTIONS in PROXY_INSTRUCTIONS
    assert CARD_INSTRUCTIONS in create_server(bridge).instructions
    tools = {t.name: t for t in await conn.list_tools()}
    assert {
        "appcard_select",
        "appcard_batch",
        "action_request",
        "task_request",
        "read_query",
    } <= tools.keys()
    schema = tools["appcard_batch"].inputSchema
    assert "maxItems" not in schema["$defs"]["CardOrder"]["properties"]["steps"]
    assert "maxItems" not in schema["$defs"]["CardStep"]["properties"]["after"]
    details = (
        await conn.call_tool("appcard_select", {"card_id": CARD, "limit": 5})
    ).structuredContent
    assert details["package_sha256"] == order(target, 1)["package_sha256"]
    assert details["total"] == 37 and len(details["actions"]) == 5
    assert details["next_offset"] == 5 and not calls
    assert (await conn.call_tool("appcard_select", {})).structuredContent["error"][
        "code"
    ] == "invalid_arguments"


@pytest.mark.parametrize("count", [1, 5, 10, 20])
async def test_one_mcp_order_and_no_replay(remote, count):
    conn, submit, bridge, target, calls = remote
    payload = order(target, count, parallel=True)
    data = await submit(payload)
    assert not data.get("error"), data
    assert not data["stopped"] and not data["unsubmitted"], str(data)[:800]
    assert list(data["results"]) == [x["task_id"] for x in payload["steps"]]
    assert all(
        r["state"] == "completed" and r["result"]["value"] == 7 for r in data["results"].values()
    )
    assert len(calls) == count
    assert (await submit(payload))["error"]["code"] == "already_submitted"
    assert len(calls) == count
    assert (
        bridge.store.db.execute("SELECT COUNT(DISTINCT receipt) FROM tasks").fetchone()[0] == count
    )


async def test_bind_order_and_abort_on_missing_value(remote, monkeypatch):
    _, submit, _, target, calls = remote

    def read(plan):
        calls.append(plan["values"]["object"])
        return {"success": True, "value": {"path": str(target)}}

    monkeypatch.setattr(execute, "run_apple", read)
    payload = order(target, 4)
    for i in (1, 2):
        payload["steps"][i].update(
            params={},
            after=[f"get-{i - 1}"],
            bind={"object": {"task_id": f"get-{i - 1}", "path": ["path" if i == 1 else "absent"]}},
        )
    data = await submit(payload)
    assert calls == [str(target)] * 2
    assert data["stopped"] == "get-2" and data["unsubmitted"] == ["get-2", "get-3"]


async def test_permissions_and_manual_boundary(remote):
    conn, submit, bridge, target, calls = remote
    user = bridge.config.principals["local"]
    user.approval_mode = "manual"
    data = await submit(order(target, 2))
    assert data["results"]["get-0"]["approval_required"]
    assert data["unsubmitted"] == ["get-1"]
    user.capabilities[:] = [c for c in user.capabilities if c != "accessibility.action"]
    data = await submit(order(target, 1))
    assert data["error"]["code"] == "forbidden"
    assert not calls


@pytest.mark.parametrize("problem", ["duplicate", "forward", "drift", "unknown", "dependency"])
async def test_reject_invalid_order_before_first_admission(remote, problem):
    _, submit, bridge, target, calls = remote
    payload = order(target, 3)
    steps = payload["steps"]
    if problem == "duplicate":
        steps[-1]["idempotency_key"] = steps[0]["idempotency_key"]
    if problem == "forward":
        steps[0]["after"] = ["get-1"]
    if problem == "drift":
        payload["package_sha256"] = "0" * 64
    if problem == "unknown":
        steps[-1]["action_id"] = "not-found"
    if problem == "dependency":
        steps[-1].update(independent=True, after=["get-0"])
    assert "error" in await submit(payload)
    assert not calls and not bridge.store.db.execute("SELECT 1 FROM tasks").fetchone()


async def test_bounded_parallel_then_barrier(finder_http):
    _, bridge, target, _ = finder_http
    payload = order(target, 8, parallel=True)
    payload["steps"][4].update(independent=False, after=["get-3"])
    active = set()
    peak = 0

    async def submit(req, deadline):
        nonlocal peak
        if req.task_id == "get-4":
            assert not active
        active.add(req.task_id)
        peak = max(peak, len(active))
        await asyncio.sleep(0)
        active.remove(req.task_id)
        return dict(state="completed", result={"success": True, "result_state": "returned"})

    data = await flow.run(bridge, lambda: "local", flow.CardOrder(**payload), submit)
    assert not data["stopped"] and peak == 3


@pytest.mark.parametrize("count", [0, 21])
def test_schema_limits(count):
    with pytest.raises(ValidationError):
        flow.CardOrder(card_id=CARD, package_sha256="a" * 64, steps=[{}] * count)


async def test_precheck_later_escape_before_first_task(remote):
    _, submit, _, target, calls = remote
    payload = order(target, 5)
    payload["steps"][-1]["params"]["object"] = str(target.parent.parent / "outside")
    assert "error" in await submit(payload)
    assert not calls


async def test_revocation_and_no_later_dispatch(remote, monkeypatch):
    _, submit, bridge, target, calls = remote

    def revoked(plan):
        calls.append(plan["action_id"])
        bridge.config.principals["local"].capabilities.remove("task.read")
        return {"success": True, "value": "sensitive"}

    monkeypatch.setattr(execute, "run_apple", revoked)
    data = await submit(order(target, 3))
    assert data["error"]["code"] == "forbidden"
    assert len(calls) == 1 and "sensitive" not in repr(data)


async def test_timeout_unknown_never_replays(finder_http):
    _, bridge, target, calls = finder_http

    async def lost(req, deadline):
        calls.append(req.task_id)
        raise TimeoutError

    data = await flow.run(bridge, lambda: "local", flow.CardOrder(**order(target, 5)), lost)
    assert data["stopped"] == "get-0" and calls == ["get-0"]
    assert data["results"]["get-0"]["error"]["code"] == "outcome_unknown"
    assert data["unsubmitted"] == [f"get-{i}" for i in range(1, 5)]


async def test_uncertain_write_is_a_barrier():
    assert not flow.success(
        {
            "state": "completed",
            "result": {"success": True, "result_state": "unclear", "verification": "not_confirmed"},
        },
        {"effect": "write"},
    )


async def test_two_dispatcher_workers_reach_adapter_before_either_returns(remote, monkeypatch):
    from threading import Barrier, get_ident

    _, submit, bridge, target, calls = remote
    barrier = Barrier(2, timeout=5)

    def synthetic(plan):
        calls.append((get_ident(), plan["action_id"]))
        barrier.wait()
        return {"success": True, "value": 7}

    monkeypatch.setattr(execute, "run_apple", synthetic)
    result = await submit(order(target, 2, parallel=True))
    assert not result["stopped"], str(result)[:800]
    assert len({thread for thread, _ in calls}) == 2
    assert len(calls) == 2
    rows = bridge.store.db.execute("SELECT started,finished FROM tasks").fetchall()
    assert len(rows) == 2 and max(r[0] for r in rows) < min(r[1] for r in rows)


@asynccontextmanager
async def chat_proxy(finder_http, http_bridge, monkeypatch):

    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from kirabridge.mcp_gateway import proxy

    _, bridge, target, calls = finder_http
    monkeypatch.setattr(proxy, "connection_observer", lambda *_: None)
    monkeypatch.setattr(
        proxy,
        "peer",
        lambda *_: Peer("fixture", url=http_bridge[1], token="local-test-" + "a" * 40),
    )

    async def no_external_catalog(*args, **kwargs):
        return {}, None

    monkeypatch.setattr(proxy, "read_dynamic_catalog", no_external_catalog)
    async with create_client_server_memory_streams() as (client, server):

        @asynccontextmanager
        async def streams():
            yield server

        monkeypatch.setattr(proxy, "stdio_server", streams)
        worker = asyncio.create_task(proxy.connect_stdio(bridge.config, "local"))
        try:
            async with asyncio.timeout(45), ClientSession(*client) as session:
                init = await session.initialize()
                assert CARD_INSTRUCTIONS in init.instructions
                tools = {t.name: t for t in (await session.list_tools()).tools}
                assert "ONE" in tools["appcard_batch"].description
                assert "appcard_batch" in tools["appcard_select"].description
                yield session, target, calls
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)


@pytest.mark.parametrize("count", [37, 320])
async def test_initialized_chat_proxy_contract(finder_http, http_bridge, monkeypatch, count):
    async with chat_proxy(finder_http, http_bridge, monkeypatch) as connection:
        await check_order(connection, count)


async def check_order(connection, count):
    import json
    import time

    session, target, calls = connection
    first = await session.call_tool("appcard_select", {"card_id": CARD})
    assert not first.isError
    payload = order(target, count, parallel=True)
    payload["steps"][-1].update(
        independent=False, after=[s["task_id"] for s in payload["steps"][:-1]]
    )
    start = time.monotonic()
    assert first.structuredContent["package_sha256"] == payload["package_sha256"]
    result = await session.call_tool("appcard_batch", {"order": payload})
    data = result.structuredContent
    print(
        "ORDER",
        count,
        len(json.dumps(payload).encode()),
        len(result.model_dump_json().encode()),
        time.monotonic() - start,
        len(calls),
    )
    assert not result.isError and not data["stopped"], str(data)[:500]
    assert not data["unsubmitted"] and not data["uncertain"]
    assert list(data["results"]) == [s["task_id"] for s in payload["steps"]]
    assert len(calls) == count
    assert "stdio_proxy" in result.meta["de.netzwerkpunkt.kirabridge/timing"]


@pytest.mark.parametrize(
    "fault", ["wrong_type", "missing", "duplicate", "unknown_binding", "empty_target"]
)
async def test_bad_dependent_static_input_stops_whole_order(remote, fault):
    _, submit, bridge, target, calls = remote
    payload = order(target, 2)
    last = payload["steps"][1]
    last["after"] = ["get-0"]
    if fault == "wrong_type":
        last["params"]["object"] = True
    if fault == "missing":
        last["params"] = {}
    if fault in ("duplicate", "unknown_binding"):
        last["bind"] = {"object" if fault == "duplicate" else "unexpected": {"task_id": "get-0"}}
    if fault == "empty_target":
        last["params"]["object"] = ""
    assert (await submit(payload))["error"]["code"] == "invalid_arguments"
    assert not calls and not bridge.store.db.execute("SELECT 1 FROM tasks").fetchone()


async def test_lookup_preserves_specific_match_and_rechecks_catalog(remote, monkeypatch):
    from kirabridge.appcards import search

    conn, _, bridge, target, calls = remote
    digest = order(target, 1)["package_sha256"]

    def hit(*args, **kwargs):
        assert kwargs["compact"] and kwargs["catalog_only"]
        return {
            "results": [
                {"card_id": CARD, "package_sha256": digest, "action_id": "get.file.property32"}
            ]
        }

    monkeypatch.setattr(search, "find", hit)
    data = (await conn.call_tool("appcard_select", {"query": "file property"})).structuredContent
    assert data["matches"][0]["action_id"] == "get.file.property32"
    assert data["package_sha256"] == digest
    bridge.config.principals["local"].approval_mode = "manual"
    denied = (await conn.call_tool("appcard_select", {"query": "file property"})).structuredContent
    assert denied["error"]["code"] == "approval_required"
    assert not calls


async def test_reject_unsafe_parallel_and_card_switch(finder_http, monkeypatch):
    from kirabridge.bridge_core.models import BridgeError

    _, bridge, target, calls = finder_http
    payload = order(target, 2, parallel=True)
    item = runtime.find(CARD)
    item["card"]["actions"][1]["effect"] = "write"
    monkeypatch.setattr(runtime, "find", lambda _: item)

    async def forbidden(*args):
        pytest.fail("No admission allowed")

    with pytest.raises(BridgeError, match="independent"):
        await flow.run(bridge, lambda: "local", flow.CardOrder(**payload), forbidden)
    item["sha256"] = "0" * 64
    with pytest.raises(BridgeError, match="Refresh"):
        await flow.run(bridge, lambda: "local", flow.CardOrder(**payload), forbidden)
    assert not calls


async def test_rejected_before_enqueue_is_not_submitted(remote):
    conn, _, bridge, target, calls = remote
    result = await conn.call_tool(
        "appcard_batch", {"order": order(target, 37), "completion_target": "bad target"}
    )
    data = result.structuredContent
    assert data["unsubmitted"] == [f"get-{i}" for i in range(37)]
    assert not data["uncertain"] and not calls
    assert not bridge.store.db.execute("SELECT 1 FROM tasks").fetchone()


async def test_http_envelope_limit(http_bridge):
    import httpx

    bridge, url = http_bridge
    boundary = bridge.config.max_task_bytes + 65536
    message = b'{"jsonrpc":"2.0","id":1,"method":"ping"}'
    async with httpx.AsyncClient(trust_env=False) as client:
        for size in (boundary - 1, boundary, boundary + 1):
            response = await client.post(
                url,
                headers={
                    "Authorization": "Bearer local-test-" + "a" * 40,
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                content=message.ljust(size),
            )
            print("HTTP", size, response.status_code)
            assert response.status_code == (413 if size > boundary else 200)


async def test_real_proxy_removes_only_order_read_timeout(finder_http, http_bridge, monkeypatch):
    import json

    import httpx

    observed = {}
    original = httpx.AsyncHTTPTransport.handle_async_request

    async def capture(self, request):
        if request.method == "POST":
            body = json.loads(request.content)
            if body.get("method") == "tools/call":
                name = body["params"]["name"]
                observed[name] = dict(request.extensions["timeout"])
        return await original(self, request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", capture)
    async with chat_proxy(finder_http, http_bridge, monkeypatch) as (session, target, calls):
        for name, args in [
            ("appcard_batch", {"order": order(target, 2)}),
            ("action_request", {"request": getter(2, target), "finder_reads": [getter(3, target)]}),
            ("appcard_select", {"query": "finder_reads appcard_batch"}),
        ]:
            result = await session.call_tool(name, args)
            assert not result.isError
        assert len(calls) == 4
    normal = observed["appcard_select"]
    assert normal == {"connect": 30, "pool": 30, "write": 30, "read": 300}
    assert observed["appcard_batch"] == observed["action_request"] == {**normal, "read": None}


async def test_ordered_discovery_keeps_denials_and_never_dispatches(remote):
    conn, _, bridge, _, calls = remote
    query = "get.file.property32 then get.file.property33"
    result = (await conn.call_tool("appcard_select", {"query": query})).structuredContent
    assert not result["executed"]
    assert [row["results"][0]["action_id"] for row in result["workflow"]] == query.split(" then ")
    assert result["requires_clarification"]
    bridge.config.principals["local"].approval_mode = "manual"
    denied = (await conn.call_tool("appcard_select", {"query": query})).structuredContent
    assert denied["error"]["code"] == "approval_required"
    assert not calls


async def test_same_mcp_connection_discovers_verified_github_update(remote, monkeypatch, tmp_path):
    import io
    import tarfile

    from test_appcard_github import publish

    from kirabridge.appcards import github

    conn, _, bridge, _, calls = remote

    async def lookup(query):
        return (await conn.call_tool("appcard_select", {"query": query})).structuredContent

    assert not (await lookup("Kupferdraht"))["results"]

    def fetch(client, url, limit, accept):
        if url == github.HEAD:
            return pin.encode()
        return stream.getvalue()

    monkeypatch.setattr(github, "fetch", fetch)
    for version, label in [(2, "Kupferdraht"), (3, "Wolkenbruch")]:
        pin = str(version) * 40
        folder = tmp_path / f"source-{version}"
        publish(folder, version, label)
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as archive:
            archive.add(folder, arcname=f"KiraBridge-App-Atlas-{pin}/dist/macos")
        github.update(runtime.store(), pin)
        result = await lookup(label)
        assert result["card_id"] == "macos.cp" and result["card_version"] == version
        assert result["matches"][0]["action_id"] == "copy-file"
    assert not (await lookup("Kupferdraht"))["results"]
    bridge.config.principals["local"].approval_mode = "manual"
    assert (await lookup("Wolkenbruch"))["error"]["code"] == "approval_required"
    assert not calls
