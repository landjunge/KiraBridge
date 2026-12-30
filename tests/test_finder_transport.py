"""Loopback HTTP, synthetic Finder package, no live app or user catalog."""
# ruff: noqa: F811

import time
from types import SimpleNamespace

import pytest
from test_appcard_run import finder_card
from test_mcp import http_bridge  # noqa: F401

from kirabridge.appcards import execute, library, package, runtime
from kirabridge.bridge_core.models import BridgeError, TaskRequest
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


def getter(i, target):
    return {
        "operation": "appcard.run",
        "task_id": f"get-{i}",
        "idempotency_key": f"key-{i}",
        "arguments": {
            "card_id": "macos.com.apple.finder",
            "action_id": f"get.file.property{i % 37}",
            "params": {"object": str(target)},
        },
    }


@pytest.fixture
async def finder_http(http_bridge, tmp_path, monkeypatch):
    from hashlib import sha256

    from test_macos_system_transport import COMMIT, make_app

    bridge, endpoint = http_bridge
    # The source archive and a Git checkout otherwise discover different
    # native contracts on a Mac. Always verify the same synthetic package.
    app = make_app(tmp_path)
    binary = app / "Contents/MacOS/KiraBridge"
    transport = bridge.system_modules.transport
    monkeypatch.setattr(transport, "app_path", app)
    monkeypatch.setattr(transport, "expected_commit", COMMIT)
    monkeypatch.setattr(
        transport, "expected_binary_sha256", sha256(binary.read_bytes()).hexdigest()
    )
    monkeypatch.setattr(transport, "_verified_binary_cache", None)
    user = bridge.config.principals["local"]
    user.approval_mode = "automatic"
    user.capabilities.append("accessibility.action")
    target = tmp_path / "workspace" / "sample.txt"
    target.write_bytes(b"fixture")
    card = finder_card()
    card["actions"] = [
        {
            "id": getter(i, target)["arguments"]["action_id"],
            "title": f"Read {i}",
            "effect": "read",
            "params": {"object": {"type": "app_object"}},
            "routes": [
                {
                    "id": "jxa",
                    "kind": "apple_event",
                    "command": "get",
                    "class": "file",
                    "property": "size",
                }
            ],
        }
        for i in range(37)
    ]
    library.add(tmp_path, package.build(card))
    monkeypatch.setattr(library, "_BUNDLED", tmp_path / "absent")
    monkeypatch.setattr(runtime, "store", lambda: tmp_path)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(
        runtime, "installed", lambda _: {"version": "1", "build": "2", "bundle": "/fixture"}
    )
    monkeypatch.setattr(runtime, "language", lambda: "de")
    monkeypatch.setattr(runtime, "adapter_fingerprint", lambda: "fixture")
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: None)
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: None)
    adapter = SimpleNamespace(
        AppleEventsAdapter=SimpleNamespace(for_app=lambda _: None),
        from_atlas_route=lambda r, v: ("get", v),
    )
    monkeypatch.setattr(runtime, "adapter_modules", lambda: (None, adapter))
    calls = []

    def synthetic(plan):
        send.handoffs.append(time.time_ns())
        calls.append(plan["action_id"])
        return {"success": True, "value": target.stat().st_size}

    monkeypatch.setattr(execute, "run_apple", synthetic)
    async with MCPClientPool() as clients:
        await clients.connect(Peer("local", url=endpoint, token="local-test-" + "a" * 40))

        async def send(reads):
            args = {"request": reads[0]}
            if len(reads) > 1:
                args["finder_reads"] = reads[1:]
            answer = await clients.call("local", "action_request", args)
            assert not answer.isError, answer.content
            send.ingress = answer.meta["de.netzwerkpunkt.kirabridge/timing"]["daemon"][
                "handler_started_unix_ns"
            ]
            return answer.structuredContent

        send.handoffs = []
        yield send, bridge, target, calls


async def test_order_and_idempotency(finder_http):
    send, bridge, target, calls = finder_http
    reads = [getter(i, target) for i in range(20)]
    for _ in range(2):
        data = await send(reads)
        assert data.get("unsubmitted") == 0, str(data)[:1200]
        assert [r["id"] for r in data["results"]] == [r["task_id"] for r in reads]
        assert all(r["state"] == "completed" for r in data["results"])
        assert calls == [r["arguments"]["action_id"] for r in reads]


async def test_manual_stops_before_second(finder_http):
    send, bridge, target, calls = finder_http
    bridge.config.principals["local"].approval_mode = "manual"
    data = await send([getter(i, target) for i in range(2)])
    assert data["unsubmitted"] == 1 and data["results"][0]["approval_required"]
    assert not calls


@pytest.mark.parametrize("change", ["write", "relative", "duplicate", "single", "other", "key"])
def test_validate_entire_input(change):
    from kirabridge.mcp_gateway.finder_reads import validate_reads

    reads = [getter(i, "/test") for i in range(1 if change == "single" else 2)]
    last = reads[-1]
    if change == "write":
        last["arguments"]["action_id"] = "set.file.name"
    elif change == "relative":
        last["arguments"]["params"]["object"] = "relative"
    elif change == "duplicate":
        last["task_id"] = reads[0]["task_id"]
    elif change == "other":
        last["operation"] = "file.write"
    elif change == "key":
        last["idempotency_key"] = reads[0]["idempotency_key"]
    with pytest.raises(BridgeError):
        validate_reads([TaskRequest(**x) for x in reads])


async def test_revocation_hides_prior_results_and_stops(finder_http, monkeypatch):
    send, bridge, target, calls = finder_http
    run = execute.run_apple

    def revoke(plan):
        bridge.config.principals["local"].capabilities.remove("task.read")
        return run(plan)

    monkeypatch.setattr(execute, "run_apple", revoke)
    data = await send([getter(i, target) for i in range(3)])
    assert data["error"]["code"] == "forbidden"
    assert len(calls) == 1 and "results" not in data


async def test_outside_root_never_reaches_adapter(finder_http):
    send, bridge, target, calls = finder_http
    data = await send([getter(0, target.parent.parent / "outside"), getter(1, target)])
    assert data["unsubmitted"] == 1 and not calls


def test_recheck_active_package(tmp_path):
    card = finder_card()
    path = tmp_path / "active.kbcard"
    path.write_bytes(package.build(card))
    package.read_active(path)["card"]["actions"].clear()
    assert package.read_active(path)["card"] == card
    path.write_bytes(b"bad")
    with pytest.raises(ValueError):
        package.read_active(path)


def test_current_feedback_document(tmp_path, monkeypatch):
    from kirabridge.appcards import search

    monkeypatch.setattr(library, "_BUNDLED", tmp_path / "missing")
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    card = finder_card()
    for version in (1, 2):
        card["version"] = version
        library.add(tmp_path, package.build(card))
        args = tmp_path, card["id"], card["actions"][0]["id"]
        assert search.feedback_document(*args) == search.locate(*args)


async def test_worker_hint_is_scoped_and_cancel_safe(bridge):
    import asyncio

    observers = [asyncio.create_task(bridge.tasks.wait_for_worker("test", 10)) for _ in range(2)]
    await asyncio.sleep(0)
    assert len(bridge.tasks._observers["test"]) == 2
    observers[0].cancel()
    with pytest.raises(asyncio.CancelledError):
        await observers[0]
    assert len(bridge.tasks._observers["test"]) == 1
    await bridge.tasks.wait_for_worker("other", 0)
    assert not observers[1].done()
    for event in bridge.tasks._observers["test"]:
        event.set()
    await observers[1]
    assert not bridge.tasks._observers


async def test_legacy_finder_reads_preserve_all_ids(finder_http):
    send, _, target, calls = finder_http
    reads = [getter(i, target) for i in range(37)]
    data = await send(reads)
    assert not data["unsubmitted"] and not data["uncertain"]
    assert [r["id"] for r in data["results"]] == [r["task_id"] for r in reads]
    assert len(calls) == 37
