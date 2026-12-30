"""Run explicitly with ATLAS pointing at the pinned export. Never send Apple events."""

# ruff: noqa: F811
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_card_workflow import CARD, chat_proxy, finder_http, http_bridge, order  # noqa: F401

from kirabridge.appcards import execute, library, runtime


async def test_thousand(finder_http, http_bridge, monkeypatch):
    from test_card_workflow import check_order

    async with chat_proxy(finder_http, http_bridge, monkeypatch) as connection:
        await check_order(connection, 1000)


async def test_finder_sequence(finder_http, http_bridge, monkeypatch):
    async with chat_proxy(finder_http, http_bridge, monkeypatch) as connection:
        await mixed(connection, monkeypatch)


async def mixed(chat_proxy, monkeypatch):
    from appatlas import jxa, runners

    session, target, calls = chat_proxy
    bundled = Path(os.environ["ATLAS"]) / "dist/macos"
    assert (bundled / "macos.com.apple.finder-2.kbcard").is_file()
    monkeypatch.setattr(library, "_BUNDLED", bundled)
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: jxa)
    monkeypatch.setattr(runtime, "atlas_modules", lambda: (runners, None))
    monkeypatch.setattr(runtime, "execution_fingerprint", lambda *_: "fixture")
    monkeypatch.setattr(runtime, "apple_path_fingerprint", lambda *_: "fixture")
    _, api = runtime.adapter_modules()
    api.AppleEventsAdapter.for_app = lambda _: SimpleNamespace(bundle_id="com.apple.finder")
    monkeypatch.setattr(
        runtime, "adapter_modules", lambda: (SimpleNamespace(AdapterError=ValueError), api)
    )

    def synthetic(plan):
        calls.append(plan["action_id"])
        return dict(success=True, value=7, verification="readback")

    monkeypatch.setattr(execute, "run_apple", synthetic)
    names = (
        ["script.make.folder"]
        + [
            "get." + suffix
            for suffix in (
                "file.class file.comment file.name file.url folder.class "
                "folder.comment folder.name folder.url "
                "file.label-index file.size folder.label-index "
                "file.creation-date file.locked file.modification-date "
                "file.name-extension folder.creation-date folder.locked "
                "folder.modification-date folder.name-extension file.physical-size"
            ).split()
        ]
        + (
            "script.exists.file script.duplicate set.file.name "
            "script.move set.file.comment set.file.label-index "
            "set.file.name-extension set.file.locked get.file.locked "
            "set.file.locked set.folder.comment "
            "set.folder.label-index set.folder.name set.folder.locked "
            "get.folder.locked set.folder.locked"
        ).split()
    )
    assert len(names) == 37
    first = await session.call_tool("appcard_select", {"card_id": CARD})
    payload = order(target, len(names))
    assert first.structuredContent["package_sha256"] == payload["package_sha256"]
    actions = {a["id"]: a for a in runtime.find(CARD)["card"]["actions"]}
    for i, (name, step) in enumerate(zip(names, payload["steps"], strict=True)):
        values = {
            "text": "sample",
            "integer": 1,
            "boolean": i in (28, 34),
            "app_object": str(target.parent if "folder" in name else target),
        }
        params = {
            k: str(target.parent) if k == "container" else values[v["type"]]
            for k, v in actions[name]["params"].items()
        }
        step.update(action_id=name, params=params, after=[f"get-{i - 1}"] if i else [])
    start = time.monotonic()
    response = await session.call_tool("appcard_batch", {"order": payload})
    data = response.structuredContent
    print(
        "mixed",
        len(calls),
        time.monotonic() - start,
        len(response.model_dump_json().encode()),
        payload["package_sha256"],
    )
    assert data.get("stopped", "error") is None, str(
        data.get("results", {}).get(data.get("stopped"), data)
    )[:1800]
    assert calls == names and not data["uncertain"] and not data["unsubmitted"]


@pytest.mark.parametrize("case", ["large", "disconnect"])
async def test_events_socket(finder_http, http_bridge, monkeypatch, case):
    """EVENTS_PY is a separate interpreter from the frozen chat-events project."""
    import asyncio
    import tempfile

    import httpx
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    _, bridge, target, calls = finder_http
    code = """
import sys, asyncio, uvicorn
from pathlib import Path
from serve import make_server, serve_private_http
from kirabridge.bridge_core.config import Config,PrincipalConfig

async def main():
    directory=Path(sys.argv[1])
    config=Config(data_dir=str(directory/'data'),port=int(sys.argv[2]),
        principals={'chatgpt':PrincipalConfig(capabilities=['task.read'],token_env='BRIDGE_TEST_TOKEN')})
    server,_,lifecycle=await make_server(config,'chatgpt',directory/'events',
        {'callbacks.example.test'},external_sender=True,private_http=True)
    original=uvicorn.Server.serve
    async def serve(self,*args,**kwargs):
        async def shutdown():
            await asyncio.to_thread(sys.stdin.readline)
            self.should_exit=True
        task=asyncio.create_task(shutdown())
        try:
            await original(self,*args,**kwargs)
        finally:
            task.cancel()
    uvicorn.Server.serve=serve
    async with lifecycle(server):
        await serve_private_http(server,directory/'t.sock')

asyncio.run(main())
"""
    with tempfile.TemporaryDirectory(dir=Path("/tmp").resolve()) as directory:
        path = Path(directory) / "t.sock"
        child = await asyncio.create_subprocess_exec(
            os.environ["EVENTS_PY"],
            "-IB",
            "-c",
            "import sys;sys.path.insert(0,'integrations/chat-events')\n" + code,
            directory,
            str(bridge.config.port),
            stdin=asyncio.subprocess.PIPE,
        )
        try:
            async with asyncio.timeout(15):
                while not path.exists():
                    assert child.returncode is None
                    await asyncio.sleep(0.05)
            async with (
                httpx.AsyncClient(
                    transport=httpx.AsyncHTTPTransport(uds=str(path)), trust_env=False, timeout=None
                ) as client,
                streamable_http_client("http://127.0.0.1:9080/mcp", http_client=client) as (
                    read,
                    write,
                    get_session_id,
                ),
                ClientSession(read, write) as session,
            ):
                init = await session.initialize()
                assert "appcard_batch" in init.instructions
                if case == "large":
                    start = time.monotonic()
                    result = await session.call_tool(
                        "appcard_batch", {"order": order(target, 420, parallel=True)}
                    )
                    print(
                        "SOCKET",
                        len(calls),
                        time.monotonic() - start,
                        len(result.model_dump_json().encode()),
                    )
                    assert (
                        not result.isError
                        and len(calls) == 420
                        and not result.structuredContent["stopped"]
                    )
                    large = order(target, 1)
                    large["steps"][0]["params"]["object"] = "/" + "x" * 2200000
                    rejected = await session.call_tool("appcard_batch", {"order": large})
                    assert (
                        rejected.structuredContent["error"]["http_status"] == 413
                        and len(calls) == 420
                    )
                    return
                # Close the caller while the first action is running. Observe the
                # surviving daemon, without resending the request.
                import threading

                entered = asyncio.Event()
                resume = threading.Event()
                loop = asyncio.get_running_loop()

                def held(plan):
                    calls.append(plan["action_id"])
                    loop.call_soon_threadsafe(entered.set)
                    assert resume.wait(5)
                    return dict(success=True, value=1)

                monkeypatch.setattr(execute, "run_apple", held)
                payload = order(target, 5)
                for i, step in enumerate(payload["steps"]):
                    step.update(task_id=f"drop-{i}", idempotency_key=f"drop-{i}")
                request = {
                    "jsonrpc": "2.0",
                    "id": 12345,
                    "method": "tools/call",
                    "params": {"name": "appcard_batch", "arguments": {"order": payload}},
                }
                headers = {
                    "MCP-Session-Id": get_session_id(),
                    "MCP-Protocol-Version": init.protocolVersion,
                    "Accept": "application/json, text/event-stream",
                }
                future = asyncio.create_task(
                    client.post("http://127.0.0.1:9080/mcp", headers=headers, json=request)
                )
                try:
                    await asyncio.wait_for(entered.wait(), 4)
                    future.cancel()
                    await asyncio.gather(future, return_exceptions=True)
                    await asyncio.sleep(0.2)
                finally:
                    resume.set()
                await asyncio.sleep(0.5)
                print("AFTER DISCONNECT", len(calls))
                assert len(calls) == 1
        finally:
            child.stdin.close()
            assert await asyncio.wait_for(child.wait(), 10) == 0
            assert not path.exists()


# Capture the production entrypoint before the getter-only fixture substitutes it.
real_apple = execute.run_apple


@pytest.mark.parametrize("note,count,index", [(False, 37, 22), (True, 42, 4)])
async def test_creation_through_proxy(finder_http, http_bridge, monkeypatch, note, count, index):
    from appatlas import jxa, pathway, runners

    from kirabridge.appcards import optimal

    app = "com.apple.Notes" if note else "com.apple.finder"
    card_id = "macos." + app.lower()
    operation = "script.make.note" if note else "script.duplicate"
    monkeypatch.setattr(library, "_BUNDLED", Path(os.environ["ATLAS"]) / "dist/macos")
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: jxa)
    monkeypatch.setattr(runtime, "atlas_modules", lambda: (runners, None))
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: pathway)
    monkeypatch.setattr(runtime, "execution_fingerprint", lambda *_: "fixture")
    monkeypatch.setattr(runtime, "apple_path_fingerprint", lambda *_: "fixture")
    _, api = runtime.adapter_modules()
    api.AppleEventsAdapter.for_app = lambda _: SimpleNamespace(bundle_id=app, dictionary={})
    monkeypatch.setattr(
        runtime, "adapter_modules", lambda: (SimpleNamespace(AdapterError=ValueError), api)
    )
    monkeypatch.setattr(execute, "run_apple", real_apple)
    async with chat_proxy(finder_http, http_bridge, monkeypatch) as (session, target, calls):

        def dispatch(plan):
            name = plan["action"]["id"]
            calls.append(name)
            if name == operation and not note:
                target.with_name("sample copy.txt").write_bytes(target.read_bytes())
            return dict(success=True, value={"id": "N"} if name == operation and note else None)

        def one(plan, op, params):
            if op == "launch":
                return SimpleNamespace(status="ok", error=None)
            assert op == "get"
            value = {"body": "<div>test</div>", "container": {"id": "F"}, "id": {"id": "N"}}[
                params["property"]
            ]
            return SimpleNamespace(status="ok", error=None, data={"value": value})

        monkeypatch.setattr(execute, "dispatch", dispatch)
        monkeypatch.setattr(optimal, "one", one)
        steps = order(target, count)["steps"]
        params = (
            {"body": "test", "container": 'kbref:[{"class":"folder","id":"F"}]'}
            if note
            else {"object": str(target)}
        )
        for i, s in enumerate(steps):
            s.update(
                action_id=operation if i == index else "get.note.name" if note else "get.file.size",
                params=params
                if i == index
                else {"object": 'kbref:[{"class":"note","id":"N"}]' if note else str(target)},
            )
        payload = dict(card_id=card_id, package_sha256=runtime.find(card_id)["sha256"], steps=steps)
        reply = await session.call_tool("appcard_batch", {"order": payload})
        data = reply.structuredContent
        print(card_id, len(calls), calls.count(operation), data.get("stopped"))
        assert data.get("stopped", "error") is None, str(
            data.get("results", {}).get(data.get("stopped"), data)
        )[:1300]
        assert len(calls) == count and calls.count(operation) == 1
        assert data["results"][f"get-{index}"]["result"]["verification"] == "readback"
