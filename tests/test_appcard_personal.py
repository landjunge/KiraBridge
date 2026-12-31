"""Personal cards at the authorized task boundary. No app is started or asked."""

import copy
from unittest.mock import AsyncMock

import pytest
from conftest import request, submit
from pydantic import ValidationError
from test_appcard_logic import card as logic_card
from test_appcard_run import finder_card

from kirabridge.appcards import library, package, personal, runtime

pytest.importorskip("appatlas.personal", reason="requires paired Atlas")
CARD = logic_card()
KEY, ACTION = CARD["id"], CARD["actions"][0]["id"]


@pytest.fixture(autouse=True)
def installed(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "store", lambda: tmp_path / "atlas")
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(personal, "_desks", {})
    library.add(runtime.store(), package.build(CARD))


async def call(bridge, mode, principal="local", **args):
    task = dict(
        id="t", principal=principal, operation="appcard.personal", args={"mode": mode, **args}
    )
    return await bridge._execute_operation(task, AsyncMock(), AsyncMock())


async def test_copy_edit_note_find_and_stale_revision(bridge):
    mine = await call(bridge, "copy", card_id=KEY)
    assert (mine["revision"], mine["saved"], mine["executable"]) == (1, False, False)
    state = {"digest": mine["digest"], "revision": 1}
    noted = await call(
        bridge, "note", card_id=KEY, action_id=ACTION, note="Zuerst Ordner prüfen", **state
    )
    assert noted["revision"] == 2
    hit = (await call(bridge, "find", query="Ordner prufen"))["results"][0]
    assert (hit["action"], hit["note"]) == (ACTION, "Zuerst Ordner prüfen")
    stale = await call(bridge, "note", card_id=KEY, action_id=ACTION, note="alt", **state)
    assert stale["error"] == "card_changed"
    changed = copy.deepcopy(CARD)
    changed["actions"][0]["title"] = "Mein Titel"
    state = {"digest": noted["digest"], "revision": 2}
    await call(bridge, "edit", card_id=KEY, card=changed, **state)
    assert (await call(bridge, "get", card_id=KEY))["card"] == changed
    # The installed card is what runs, and it stays as it was.
    assert runtime.find(KEY)["card"] == CARD
    again = await call(bridge, "copy", card_id=KEY)
    assert again["error"] == "card_exists"


async def test_saved_cards_survive_a_restart_and_stay_with_their_owner(bridge, monkeypatch):
    mine = await call(bridge, "copy", card_id=KEY)
    saved = await call(bridge, "save", card_id=KEY)
    assert (saved["saved"], saved["snapshot"]) == (True, 1)
    state = {"digest": mine["digest"], "revision": 1}
    noted = await call(bridge, "note", card_id=KEY, action_id=ACTION, note="ungesichert", **state)
    assert not noted["saved"]
    assert (await call(bridge, "list", "other"))["cards"] == []
    refused = await call(bridge, "load", "other", card_id=KEY, snapshot=1)
    assert refused["error"] == "not_found"

    monkeypatch.setattr(personal, "_desks", {})
    listed = await call(bridge, "list")
    assert listed["snapshots"] == {KEY: [1]} and listed["cards"][0]["saved"]
    assert (await call(bridge, "get", card_id=KEY))["notes"] == {}


async def test_a_broken_snapshot_is_reported_and_not_loaded(bridge, monkeypatch):
    await call(bridge, "copy", card_id=KEY)
    await call(bridge, "save", card_id=KEY)
    folder = personal.desk(bridge.config, "local").folder
    (folder / f"{KEY}.000001.json").write_text("{}")
    monkeypatch.setattr(personal, "_desks", {})
    listed = await call(bridge, "list")
    assert listed["cards"] == [] and listed["problems"][0]["card_id"] == KEY


async def test_merge_keeps_both_sides_and_names_conflicts(bridge):
    mine = await call(bridge, "copy", card_id=KEY)
    own, new = copy.deepcopy(CARD), copy.deepcopy(CARD)
    own["actions"][0]["title"] = "Meiner"
    new["actions"][0]["title"] = "Neuer"
    state = {"digest": mine["digest"], "revision": 1}
    edited = await call(bridge, "edit", card_id=KEY, card=own, **state)
    state = {"digest": edited["digest"], "revision": 2}
    clash = await call(bridge, "merge", card_id=KEY, base=CARD, incoming=new, **state)
    assert clash["merged"] is False and clash["conflicts"] and clash["revision"] == 2
    new["actions"][0]["title"] = CARD["actions"][0]["title"]
    new["version"] += 1
    merged = await call(bridge, "merge", card_id=KEY, base=CARD, incoming=new, **state)
    card = (await call(bridge, "get", card_id=KEY))["card"]
    assert (merged["version"], card["actions"][0]["title"]) == (new["version"], "Meiner")


async def test_describe_uses_the_status_of_this_host(bridge, monkeypatch):
    route = CARD["actions"][0]["routes"][0]
    row = {"route": route["id"], "kind": route["kind"], "status": "unverified", "runs": 0}
    monkeypatch.setattr(runtime, "ranked", lambda item: (None, {ACTION: [dict(row)]}))
    await call(bridge, "copy", card_id=KEY)
    told = await call(bridge, "describe", card_id=KEY, action_id=ACTION)
    assert told["routes"][0]["usable_evidence"] is False
    assert told["execution_authorized"] is False


@pytest.mark.parametrize(
    "args", [{"mode": "copy"}, {"mode": "list", "card_id": "x"}, {"mode": "save", "query": "x"}]
)
def test_each_mode_takes_only_its_fields(args):
    with pytest.raises(ValidationError):
        personal.PersonalInput.model_validate(args)


async def test_bad_input_is_named(bridge):
    for mode, args, code in (
        ("get", {"card_id": "nicht.da"}, "not_found"),
        ("create", {"card": {"id": "x"}}, "invalid_arguments"),
        ("create", {"card": finder_card()}, "invalid_arguments"),
    ):
        assert (await call(bridge, mode, **args))["error"] == code


async def test_a_refusal_ends_as_failed_and_not_as_unknown(bridge):
    value = request("appcard.personal", {"mode": "get", "card_id": "nicht.da"}, task_id="refused")
    submit(bridge, value)
    task = bridge.store.claim("test-worker", 30)
    bridge.tasks.owner = "test-worker"
    await bridge.tasks._execute(task)
    assert bridge.store.get("refused")["state"] == "failed"
