import json
import os
from pathlib import Path

import pytest
from test_appcard_run import finder_card

from kirabridge.appcards import execute, library, package, queries, runtime, schema, search
from kirabridge.bridge_core.models import BridgeError
from kirabridge.permissions import automatic_for
from kirabridge.read_query import ReadQuery, read_query_async


def install(tmp_path, monkeypatch, card=None):
    card = card or finder_card()
    store = tmp_path / "store"
    library.add(store, package.build(card))
    monkeypatch.setattr(runtime, "store", lambda: store)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "adapter_modules", lambda: ("adapters",))
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: None)
    monkeypatch.setattr(
        runtime,
        "ranked",
        lambda item: (
            {"bundle": "com.apple.finder", "version": "1", "build": "2"},
            {"script.delete.file": [{"route": "jxa", "status": "carried"}]},
        ),
    )
    return store, card


def companion(store, card, folder, **entry):
    action = card["actions"][0]
    digest = next(iter((store / "macos").glob("*/*.kbcard")))
    data = {
        "format": search.FORMAT,
        "card": {"package_sha256": package.read(digest)["sha256"]},
        "actions": [
            {
                "id": action["id"],
                "digest": schema.action_digest(card, action, action["routes"][0]),
                "title": {"de": "Datei in den Papierkorb legen"},
                "keywords": {"de": ["wegwerfen"]},
                **entry,
            }
        ],
    }
    (folder / "search").mkdir(parents=True)
    (folder / "search" / "finder.json").write_text(json.dumps(data))
    (store / "sources.json").write_text(json.dumps([str(folder)]))


def test_find_answers_in_german_and_english_and_reads_unchanged_cards_once(tmp_path, monkeypatch):
    store, _ = install(tmp_path, monkeypatch)
    for query in ("datei löschen", "delete file", "Datei entfernen"):
        found = search.find(store, query)
        assert [r["action_id"] for r in found["results"]] == ["script.delete.file"]
        assert found["results"][0]["status"] == "carried"
    assert not search.find(store, "termin anlegen")["results"]
    assert not search.find(store, "datei", effect="read")["results"]
    assert search.find(store)["apps"][0]["actions"] == 1
    monkeypatch.setattr(package, "read", lambda path: pytest.fail("unchanged card read again"))
    assert search.find(store, "datei")["total"] == 1


@pytest.mark.parametrize("matching", [True, False])
def test_companion_texts_count_only_for_exactly_this_card(tmp_path, monkeypatch, matching):
    store, card = install(tmp_path, monkeypatch)
    extra = {} if matching else {"digest": "0" * 64}
    companion(store, card, tmp_path / "source", **extra)
    assert bool(search.find(store, "wegwerfen")["results"]) is matching
    title = search.describe(store, card["id"], "script.delete.file")["title"]
    assert (title == "Datei in den Papierkorb legen") is matching


def test_preflight_runs_nothing_and_names_what_is_missing(tmp_path, monkeypatch, config):
    _, card = install(tmp_path, monkeypatch)
    monkeypatch.setattr(execute, "dispatch", lambda plan: pytest.fail("preflight ran"))
    args = execute.AppCardRunInput(card_id=card["id"], action_id="script.delete.file")
    reply = execute.preflight(args, None)
    assert not reply["ready"] and not reply["executed"]
    assert reply["problems"][0]["code"] == "invalid_arguments"
    with pytest.raises(BridgeError, match="not installed"):
        queries.answer(
            "appcard.describe",
            queries.AppCardDescribeInput(card_id="macos.none", action_id="x"),
            None,
        )


async def test_clients_reach_the_catalog_through_read_query(bridge, config, tmp_path, monkeypatch):
    install(tmp_path, monkeypatch)
    policy = config.principals["local"]
    policy.capabilities.append("accessibility.action")
    query = ReadQuery(operation="appcard.find", arguments={"query": "datei"})
    with pytest.raises(BridgeError, match="task_request"):
        await read_query_async(bridge, "local", query)
    # "Mittel": catalog reads need no approval; running an action still does.
    policy.permission_level = "medium"
    assert not automatic_for(policy, "appcard.run")
    reply = await read_query_async(bridge, "local", query)
    assert reply["operation"] == "appcard.find" and reply["total"] == 1
    with pytest.raises(BridgeError, match="Check these arguments"):
        bad = ReadQuery(operation="appcard.find", arguments={"run": True})
        await read_query_async(bridge, "local", bad)
    policy.capabilities = [c for c in policy.capabilities if c != "accessibility.action"]
    with pytest.raises(BridgeError):
        await read_query_async(bridge, "local", query)
    with pytest.raises(ValueError):
        ReadQuery(operation="appcard.find", path="/tmp")


async def test_console_shows_real_access_without_token_names(bridge, config, monkeypatch):
    from unittest.mock import AsyncMock

    import httpx

    from kirabridge.approval_console import ORIGIN, ApprovalConsole, signed_token
    from kirabridge.operator_application import operator_application

    key = "card-console-test-" + "x" * 48
    config.principals["local"].token_env = "KB_SECRET_TOKEN_NAME"
    app = ApprovalConsole(operator_application(bridge), key)
    # The service and process inventory is the host's business, not this test's.
    control = app.control_center.service
    monkeypatch.setattr(control, "snapshot", AsyncMock(return_value={"services": []}))
    monkeypatch.setattr(app.control_center, "_cli_inventory", AsyncMock(return_value=([], None)))
    headers = {"Authorization": "Bearer " + signed_token(key, "session"), "Origin": ORIGIN}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        reply = await client.get("/api/cli", headers=headers)
    access = reply.json()["access"]["local"]
    assert access["capabilities"] and set(access) == {
        "level",
        "capabilities",
        "roots",
        "read_roots",
    }
    assert "KB_SECRET_TOKEN_NAME" not in reply.text


@pytest.mark.skipif(
    not os.environ.get("KIRABRIDGE_ATLAS_DIST"),
    reason="needs a dist/macos folder of the separate App Atlas project",
)
def test_real_atlas_companion_titles_the_finder_size_action(tmp_path, monkeypatch):
    dist = Path(os.environ["KIRABRIDGE_ATLAS_DIST"])
    store = tmp_path / "store"
    library.add(
        store,
        max(
            dist.glob("macos.com.apple.finder-*.kbcard"),
            key=lambda p: int(p.stem.rsplit("-", 1)[1]),
        ).read_bytes(),
    )
    (store / "sources.json").write_text(json.dumps([str(dist)]))
    monkeypatch.setattr(runtime, "store", lambda: store)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "atlas_apple_translation", lambda: None)
    monkeypatch.setattr(runtime, "ranked", lambda item: (None, {}))
    described = search.describe(store, "macos.com.apple.finder", "get.file.size")
    assert described["title"] == "Datei: Größe lesen · Finder"
    for query in ("Finder Dateigröße ermitteln", "Dateigröße im Finder ermitteln"):
        hit = search.find(store, query, catalog_only=True)["results"][0]
        assert hit["action_id"] == "get.file.size"
    # The logical length comes before the space the file occupies on disk.
    found = search.find(store, "Dateigröße im Finder", limit=5)["results"]
    assert [r["action_id"] for r in found[:2]] == ["get.file.size", "get.file.physical-size"]


def test_search_describes_evidence_for_selected_route_only(tmp_path, monkeypatch):
    store, card = install(tmp_path, monkeypatch)
    hit = search.find(store, "Datei löschen")["results"][0]
    assert hit["available"] and hit["selected_route"] == "jxa"
    assert not hit["route_proven"] and hit["permission_status"] == "not_checked"
    offline = search.find(store, "Datei löschen", catalog_only=True)["results"][0]
    assert offline["route_proven"] is offline["available"] is offline["selected_route"] is None
    action = card["actions"][0]
    action["routes"].insert(0, {"kind": "visual", "id": "overlay"})
    routes = {
        action["id"]: [
            {"route": "overlay", "status": "approved"},
            {"route": "jxa", "status": "unverified"},
        ]
    }
    actual = search.route_info(card, action, {}, routes)
    assert actual["selected_route"] == "jxa" and actual["status"] == "unverified"
    assert actual["available"] and not actual["route_proven"]


def test_compound_query_words_are_split_and_fillers_dropped():
    assert search.query_words("Dateigröße im Finder") == ["datei", "groesse", "finder"]
    assert search.query_words("Erstellungsdatum der Datei") == ["erstellungsdatum", "datei"]
    assert search.query_words("im") == ["im"]


def test_companion_replaced_same_length_and_mtime(tmp_path, monkeypatch):
    import os

    store, card = install(tmp_path, monkeypatch)
    companion(store, card, tmp_path / "source")
    path = tmp_path / "source/search/finder.json"
    old = path.stat()
    assert search.find(store, "wegwerfen")["results"]
    new = path.with_suffix(".tmp")
    new.write_text(path.read_text().replace("wegwerfen", "neueswort"))
    os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
    new.replace(path)
    assert not search.find(store, "wegwerfen")["results"]
    assert search.find(store, "neueswort")["results"]


def test_catalog_requires_requested_product_and_whole_words(tmp_path, monkeypatch):
    cards = []
    for app, title, effect in [
        ("Photos", "Bild bearbeiten", "write"),
        ("Logic Pro", "Projekt öffnen", "read"),
        ("System Events", "Status anzeigen Modelle", "read"),
        ("Finder", "Datei Größe lesen", "read"),
    ]:
        app_id = "com.apple." + app.lower().replace(" ", "")
        card = {"app": {"name": app, "id": app_id}, "id": "macos." + app_id}
        action = {
            "id": "example",
            "title": title,
            "effect": effect,
            "routes": [{"kind": "adapter"}],
            "params": {},
        }
        docs = search.Documents([search.document(card, action, {})])
        cards.append(({"card": card}, docs))
    monkeypatch.setattr(search, "index", lambda root: cards)

    def find(query):
        return search.find(tmp_path, query, catalog_only=True)

    for query in (
        "Welche Agenten arbeiten gerade?",
        "arbeiten",
        "app",
        "Öffne die 4AllPass App-Karte",
        "ThreadDesk Status anzeigen",
        "TollGate Modelle anzeigen",
        "UnbekanntesProdukt Projekt öffnen",
        "Finder Größe löschen",
        "Bild bearbeiten ermitteln",
        "Zeige mir Bild bearbeiten",
        "Bitte Datei Datei",
    ):
        result = find(query)
        assert not result["results"] and not result["partial_match"], query
    assert find("Bild bearbeiten")["results"][0]["effect"] == "write"
    assert find("Projekt öffnen")["results"][0]["app"] == "Logic Pro"
    for query in (
        "Dateigröße im Finder",
        "Finder Dateigröße ermitteln",
        "Dateigröße im Finder ermitteln",
        "Wie groß ist die Datei im Finder?",
        "Finder file size",
    ):
        result = find(query)
        assert not result["partial_match"] and result["total"] == 1
        assert result["results"][0]["app"] == "Finder"
    partial = find("Zeige mir die Dateigröße im Finder")
    assert partial["partial_match"] and partial["total"] == 1
    assert partial["results"][0]["app"] == "Finder"


def test_notes_keyword_search_is_specific_to_find(tmp_path, monkeypatch):
    docs = []
    card = {"id": "macos.com.apple.notes.text", "app": {"id": "com.apple.Notes", "name": "Notes"}}
    for op in ("find", "delete"):
        action = {
            "id": op,
            "title": op,
            "params": {},
            "effect": "read" if op == "find" else "destructive",
            "routes": [{"kind": "adapter", "adapter": "macos.notes", "operation": op}],
        }
        docs.append(search.document(card, action, {}))
    monkeypatch.setattr(search, "index", lambda root: [({"card": card}, search.Documents(docs))])
    for query in ("Notizen nach einem Stichwort durchsuchen", "Notiz nach Suchbegriff finden"):
        found = search.find(tmp_path, query, app="Notizen", catalog_only=True)
        assert [row["action_id"] for row in found["results"]] == ["find"]
        assert not found["partial_match"]


def test_calendar_event_vocabulary_does_not_match_calendar_deletion(tmp_path, monkeypatch):
    card = finder_card()
    card["app"].update(id="com.apple.iCal", name="Calendar")
    card["id"] = "macos.com.apple.ical"
    for action in card["actions"]:
        action["routes"][0]["class"] = "event"
    store, _ = install(tmp_path, monkeypatch, card)
    assert search.find(store, "Ereignis löschen", app="Kalender", catalog_only=True)["results"]
    assert not search.find(store, "Ereignis löschen", app="Finder", catalog_only=True)["results"]
    assert not search.find(store, "Kalender löschen", app="Kalender", catalog_only=True)["results"]


def test_find_uses_atlas_localized_app_name(tmp_path, monkeypatch):
    from types import SimpleNamespace

    card = finder_card()
    card["app"].update(id="com.apple.reminders", name="Reminders")
    card["id"] = "macos.com.apple.reminders"
    store, _ = install(tmp_path, monkeypatch, card)
    atlas = SimpleNamespace(search=SimpleNamespace(GERMAN_APPS={"Reminders": "Erinnerungen"}))
    monkeypatch.setattr(runtime, "atlas_pathway", lambda: atlas)
    for name in ("Erinnerungen", "Apple Erinnerungen", "Reminders", card["id"]):
        assert search.find(store, "", app=name, catalog_only=True)["results"]
    assert not search.find(store, "", app="Erinner", catalog_only=True)["results"]
