"""Authorized task boundary with fixture runners. Never operate a real app or website."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest
from conftest import request, submit
from pydantic import ValidationError

from kirabridge.appcards import advice, execute, runtime
from kirabridge.appcards import experience as xp
from kirabridge.bridge_core.models import BridgeError, UncertainExecution
from kirabridge.browser import cards, finding, service, site_selection
from kirabridge.browser.operation import BrowserCardInput

LOCAL_CARDS = service.call


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "store", lambda: tmp_path / "atlas")
    monkeypatch.setattr(service, "call", AsyncMock(return_value={"ok": True, "page": "PRIVATE"}))


async def call(bridge, op, args, identity="local", *, name="PRIVATE", progress=None):
    task = dict(id=name, principal=identity, operation=op, args=args)
    return await bridge._execute_operation(task, AsyncMock(), progress or AsyncMock())


async def test_desktop_mutation_uses_exact_plan_and_one_handle(bridge, monkeypatch):
    from test_appcard_run import finder_card

    from kirabridge.appcards import library, package, search

    if not advice.implementation():
        pytest.skip("requires paired Atlas")
    card = finder_card()
    library.add(runtime.store(), package.build(card))
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    item, doc = search.locate(runtime.store(), card["id"], card["actions"][0]["id"])
    action = doc["action"]
    plan = dict(
        card_id=card["id"],
        action_id=action["id"],
        package_sha256=item["sha256"],
        card=card,
        action=action,
        route=action["routes"][0],
        route_id="jxa",
        kind="apple_event",
        status="unknown",
        version=1,
        targets={"object": "PRIVATE"},
        app_revision=["app", "1", "2"],
    )
    monkeypatch.setattr(execute, "prepare", lambda *_: plan)
    monkeypatch.setattr(execute, "run_apple", lambda _: {"success": True, "value": "PRIVATE"})
    monkeypatch.setattr(execute, "output_files", lambda _: {})
    monkeypatch.setattr(execute, "written_files", lambda *_: None)
    args = {"card_id": card["id"], "action_id": action["id"]}
    result = await call(bridge, "appcard.run", args)
    handle = result["card_feedback"]
    assert handle["binding"] == advice.implementation().desktop(item, doc)["binding"]
    assert handle["state"] == "unclear" and handle["stored"]
    alert = result["atlas_alert"]
    assert all(handle[k] == alert[k] for k in ("attempt", "subject"))
    plan["app_revision"][2] = "3"
    second = (await call(bridge, "appcard.run", args, name="other"))["card_feedback"]
    assert handle["environment"] != second["environment"]
    page = await call(bridge, "appcard.feedback", {"mode": "export"})
    assert len(page["records"]) == 2 and "PRIVATE" not in json.dumps(page)


async def test_task_replay_feedback_delta_and_owner(bridge):
    value = request("browser.card", {"card": "github.stand"}, task_id="secret-fixture")
    submit(bridge, value)
    task = bridge.store.claim("test-worker", 30)
    bridge.tasks.owner = "test-worker"
    await bridge.tasks._execute(task)
    done = bridge.store.get(value.task_id)
    assert done["state"] == "completed", done["error"]
    handle = done["result"]["card_feedback"]
    assert handle["stored"] and handle["state"] == "returned"
    submit(bridge, value)
    assert service.call.await_count == 1
    page = await call(bridge, "appcard.feedback", {"mode": "export"})
    assert len(page["records"]) == 1 and not page["more"]
    assert "secret-fixture" not in str(page) and "PRIVATE" not in str(page)
    note = {"attempt": handle["attempt"], "issue": "mask_miss", "completed": True}
    first = await call(bridge, "appcard.feedback", note)
    assert await call(bridge, "appcard.feedback", note) == first
    with pytest.raises(BridgeError):
        await call(bridge, "appcard.feedback", note, "other")
    with pytest.raises(BridgeError):
        await call(bridge, "appcard.feedback", {**note, "issue": "ok"})
    delta = await call(bridge, "appcard.feedback", {"mode": "export", "after": page["next"]})
    assert delta["records"] == [first["record"]] and delta["next"] == page["next"] + 1
    assert service.call.await_count == 1


async def test_shared_web_step_uses_only_matching_binding_and_owner(bridge, monkeypatch):
    if not advice.implementation():
        pytest.skip("requires paired Atlas")
    entry = next(f for f in finding.functions() if f["id"] == "entwurf.verwalten")
    binding = site_selection.function_result(entry, request="entwurf.liste")["card_state"][
        "binding"
    ]
    assert binding
    action = {"card": "entwurf.liste"}
    for selection in (action, {**action, "function_binding": "1" * 64}):
        result = await call(bridge, "browser.card", selection)
        assert result["card_feedback"]["category"] == "unbound"
    response = await call(bridge, "browser.card", {**action, "function_binding": binding})
    handle = response["card_feedback"]
    assert handle["binding"] == binding
    assert service.call.await_args.args == ("entwurf.liste", {})
    await call(bridge, "appcard.feedback", {"issue": "slow", "attempt": handle["attempt"]})

    async def selection(card, params, **kwargs):
        assert card == "karten"
        return await cards.cards_list(None, **params)

    monkeypatch.setattr(service, "call", selection)
    for principal in ("local", "other"):
        data = await call(
            bridge,
            "browser.card",
            {"card": "karten", "params": {"suche": "entwurf.liste"}},
            principal,
        )
        assert "card_feedback" not in data
        shown = next(
            f["card_state"] for f in data["funktionen"] if f["card_state"]["binding"] == binding
        )
        assert shown["experience"]["issues"] == ({"slow": 1} if principal == "local" else {})
        assert shown["available"] is None


@pytest.mark.parametrize("error", [UncertainExecution("x", "PRIVATE"), asyncio.CancelledError()])
async def test_cancel_or_unknown_never_redispatch(bridge, error):
    service.call.side_effect = error
    progress = AsyncMock()
    with pytest.raises(type(error)):
        await call(bridge, "browser.card", {"card": "github.stand"}, progress=progress)
    handle = progress.await_args.args[0]["card_feedback"]
    assert handle["state"] == "unclear"
    assert service.call.await_count == 1 and "PRIVATE" not in repr(handle)


async def test_effective_browser_route(bridge, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "folder", lambda: tmp_path)

    async def run(where=""):
        result = await call(bridge, "browser.card", {"card": "browser.sehen", "browser": where})
        return result["card_feedback"]["environment"]

    own = await run()
    assert own == await run("eigen")
    service.starter(tmp_path).touch()
    assert await run() == await run("chrome") != own


async def test_cancel_during_storage_observes_same_write(bridge, monkeypatch):
    import threading

    loop = asyncio.get_running_loop()
    saving, release = asyncio.Event(), threading.Event()
    save = xp.store.save
    calls = []

    def once(*args):
        calls.append(True)
        loop.call_soon_threadsafe(saving.set)
        assert release.wait(5)
        return save(*args)

    monkeypatch.setattr(xp.store, "save", once)
    progress = AsyncMock()
    task = asyncio.create_task(
        call(bridge, "browser.card", {"card": "github.stand"}, progress=progress)
    )
    await asyncio.wait_for(saving.wait(), 3)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert progress.await_args.args[0]["card_feedback"]["stored"]
    assert calls == [True] and service.call.await_count == 1


async def test_io_error_does_not_change_operation(bridge, monkeypatch):
    def fail(*_):
        raise OSError("PRIVATE")

    monkeypatch.setattr(xp.store, "save", fail)
    result = await call(bridge, "browser.card", {"card": "github.stand"})
    assert result["ok"] and not result["card_feedback"]["stored"]
    assert service.call.await_count == 1 and "PRIVATE" not in str(result["card_feedback"])


@pytest.mark.parametrize(
    "data",
    [
        {"mode": "export", "issue": "ok"},
        {"issue": "ok", "attempt": "0" * 64, "comment": "arbitrary"},
        {"attempt": "1" * 64, "issue": "arbitrary"},
        {"mode": "inspect"},
        {"attempt": "a" * 64, "issue": "ok", "elapsed_ms": True},
    ],
)
def test_closed_feedback_schema(data):
    with pytest.raises(ValidationError):
        xp.FeedbackInput(**data)
    with pytest.raises(ValidationError):
        BrowserCardInput(card="github.stand", function_binding="private")


@pytest.mark.parametrize(
    ("response", "state"),
    [
        ({"ok": True}, "returned"),
        ({"ok": True, "partial": True}, "partial"),
        ({"ok": False}, "failed"),
        ({"ok": False, "fehler": "unbestaetigt"}, "unclear"),
        ({"ok": True, "geklickt": "fixture", "wartet_auf": "chrome"}, "unclear"),
        ({"ok": True, "freigabe": "g1", "zustand": "wartet"}, "pending"),
        ({"ok": False, "freigabe": "g1", "ergebnis": {"fehler": "unbestaetigt"}}, "unclear"),
        ({}, "unclear"),
        ({"session_handle_pending": True}, "pending"),
    ],
)
def test_web_responses_are_not_promoted(response, state):
    assert xp.outcome(response, browser=True)[0] == state


async def test_chatgpt_mcp_closed_loop_without_browser_or_private_state(
    bridge, config, tmp_path, monkeypatch
):
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    from kirabridge.mcp_gateway.server import create_server

    if not advice.implementation():
        pytest.skip("requires paired Atlas")
    policy = config.principals["local"].model_copy(deep=True)
    policy.permission_level = "full"
    policy.client_type = "chatgpt"
    policy.capabilities.append("accessibility.action")
    config.principals["chatgpt"] = policy
    monkeypatch.setattr(service, "call", LOCAL_CARDS)
    monkeypatch.setattr(service, "folder", lambda: tmp_path / "offline")
    assert all(cards.without_browser(k) for k in ("karten", "ebay.grenzen"))

    async def consume_one():
        for _ in range(500):
            task = bridge.store.claim(bridge.tasks.owner, 30)
            if task:
                assert task["operation"] in ("appcard.feedback", "browser.card")
                await bridge.tasks._execute(task)
                return
            await asyncio.sleep(0.005)
        raise AssertionError("fixture worker received no task")

    async with connect(create_server(bridge, principal="chatgpt")._mcp_server) as client:

        async def submit_one(name, operation, arguments):
            worker = asyncio.create_task(consume_one())
            try:
                response = await client.call_tool(
                    "action_request",
                    {"request": request(operation, arguments, task_id=name).model_dump()},
                )
                data = response.structuredContent
                assert data and data.get("id") == name, data
                await worker
                if data.get("state") in {"queued", "running", "accepted"}:
                    data = (await client.call_tool("task_get", {"task_id": name})).structuredContent
                assert data.get("state") == "completed", data.get("error")
                return data["result"]
            finally:
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)

        selection = {"card": "karten", "params": {"suche": "ebay.grenzen"}}

        def state(answer):
            return next(
                f["card_state"] for f in answer["funktionen"] if f["funktion"] == "ebay.grenzen"
            )

        before = state(await submit_one("first-choice", "browser.card", selection))
        answer = await submit_one(
            "limits",
            "browser.card",
            {"card": "ebay.grenzen", "function_binding": before["binding"]},
        )
        assert answer["nicht_moeglich"]
        handle = answer["card_feedback"]
        assert handle["binding"] == before["binding"] and handle["state"] == "returned"
        await submit_one("note", handle["operation"], {"attempt": handle["attempt"], "issue": "ok"})
        after = state(await submit_one("second-choice", "browser.card", selection))
        assert before["level"] == after["level"]
        assert after["experience"] == {"states": {"returned": 1}, "issues": {"ok": 1}}
        export = await submit_one("export", "appcard.feedback", {"mode": "export"})
        assert len(export["records"]) == 1
        assert "nicht_moeglich" not in repr(export)
        navigation = pytest.importorskip("appatlas.navigation")

        entry = next(f for f in finding.functions() if f["id"] == "ebay.grenzen")
        row = advice.implementation().website(site_selection.sanitized(entry))
        events = []
        run = navigation.collect({row["key"]: row}, {}, [export], events)
        assert not events
        assert run["active"][handle["attempt"]]["step"] == "ebay.grenzen"


async def test_exact_card_names_return_every_matching_profile_and_only_the_requested_step():
    catalog = finding.functions()
    for name in sorted({s for f in catalog for s in f["ablauf"] if s in cards.CARDS}):
        answer = await cards.cards_list(None, name)
        expected = {(f["website"], f["id"]) for f in catalog if name in f["ablauf"]}
        assert [c["karte"] for c in answer["karten"]] == [name]
        assert {(f["website"], f["funktion"]) for f in answer["funktionen"]} == expected
        for match in answer["funktionen"]:
            assert match["ablauf"] == [name]
            assert match["wirkung"] == cards.CARDS[name]["wirkung"]
            if advice.implementation():
                assert match["card_state"]["binding"] == match["advice"]["binding"]


async def test_index_hints_must_match_selection_and_revision(tmp_path):
    if not advice.implementation():
        pytest.skip("requires paired Atlas")
    entry = next(f for f in finding.functions() if f["id"] == "entwurf.verwalten")
    row = advice.implementation().website(site_selection.sanitized(entry))
    root = runtime.store()
    root.mkdir(exist_ok=True)

    async def lookup(binding):
        hints = {
            "binding": binding,
            "terms": [],
            "warnings": [],
            "open_steps": ["entwurf.loeschen", "entwurf.liste"],
            "segment_review": ["not_a_step"],
        }
        (root / "evolution.json").write_text(
            json.dumps({"format": "kb-discovery-delta/1", "changes": {row["key"]: hints}})
        )
        result = await cards.cards_list(None, "entwurf.liste")
        return next(f for f in result["funktionen"] if f["funktion"] == entry["id"])

    shown = await lookup(row["binding"])
    assert shown["card_state"]["navigation_hints"] == {"open_steps": ["entwurf.liste"]}
    assert "entwurf.loeschen" not in repr(shown)
    stale = await lookup("0" * 64)
    assert "navigation_hints" not in stale["card_state"]
