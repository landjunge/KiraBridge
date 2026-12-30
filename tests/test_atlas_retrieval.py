"""Isolated test stores, with optional packaged Atlas fixtures over authenticated MCP."""

# ruff: noqa: F401, F811
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from test_appcard_search import companion, install
from test_appcard_windows_catalog import calculator
from test_guarded_cli_input import chat_client
from test_mcp import http_bridge
from test_session_return import key_visible, literal_visible, visible

from kirabridge.appcards import library, package, queries, runtime, search
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


def test_surface_bound_to_package_action_and_app_only(tmp_path, monkeypatch):
    store, card = install(tmp_path, monkeypatch)
    meta = {
        "app_id": card["app"]["id"],
        "id": "test.info",
        "version": 1,
        "state": "details",
        "anchor": "discard",
        "sha256": "a" * 64,
        "effect": "freigabe",
        "title": "NEVER COPY",
        "rect": [1, 2, 3, 4],
    }
    companion(
        store,
        card,
        tmp_path / "source",
        surfaces=[dict(meta, app_id="other.app"), dict(meta, sha256="wrong"), meta],
    )
    args = queries.AppCardFindInput(surface="discard", catalog_only=True)
    (hit,) = queries.answer("appcard.find", args, None)["results"]
    (mask,) = hit["surfaces"]
    assert mask["requires_release"] and not mask["live"]
    assert not mask.keys() & {"title", "rect"} and "NEVER COPY" not in repr(hit)
    assert hit["available"] is None
    assert not search.find(store, surface="unknown")["results"]
    assert not search.find(tmp_path / "unrelated", surface="discard")["results"]
    path = tmp_path / "source/search/finder.json"
    blob = json.loads(path.read_bytes())
    blob["actions"][0]["digest"] = "0" * 64
    path.write_text(json.dumps(blob))
    assert not search.find(store, surface="discard")["results"]


def test_concurrent_import_and_host_filter(tmp_path, monkeypatch):
    store, _ = install(tmp_path, monkeypatch)
    data = package.build(calculator())
    with ThreadPoolExecutor(max_workers=5) as pool:
        added = list(pool.map(lambda _: library.add(store, data)["imported"], range(10)))
    assert sum(added) == 1
    assert not search.find(store, "math.add", catalog_only=True)["results"]
    monkeypatch.setattr(runtime, "host_platform", lambda: "windows")
    for term in ("", "math.add", "Rechner", "square root"):
        found = search.find(store, term, app="Microsoft.WindowsCalculator", catalog_only=True)
        if term == "square root":
            assert not found["results"]
            continue
        (hit,) = found["results"]
        assert hit["action_id"] == "math.add" and hit["platform"] == "windows"
        assert hit["surfaces"][0]["anchors"][1] == "plusButton"
    assert not search.find(store, "123", app="Rechner")["results"]
    monkeypatch.setattr(runtime, "host_platform", lambda: "linux")
    assert search.find(store)["total"] == 0


@pytest.mark.skipif(not os.environ.get("KIRABRIDGE_ATLAS_DIST"), reason="external Atlas archives")
async def test_real_chatgpt_lookup(chat_client, key_visible, http_bridge, tmp_path, monkeypatch):
    from test_macos_provider import provider

    dist = Path(os.environ["KIRABRIDGE_ATLAS_DIST"])
    root = tmp_path / "store"
    assert library.add_source(root, dist)
    monkeypatch.setattr(runtime, "store", lambda: root)
    monkeypatch.setattr(runtime, "host_platform", lambda: "macos")
    monkeypatch.setattr(runtime, "ranked", lambda _: pytest.fail("Discovery probed real apps"))
    bridge, *_ = key_visible
    monkeypatch.setattr(bridge, "macos", provider())
    policy = bridge.config.principals["chatgpt"]
    policy.capabilities.extend(["accessibility.action", "process.inspect"])
    policy.permission_level = "full"
    _, endpoint = http_bridge
    async with MCPClientPool() as pool:
        await pool.connect(Peer("chatgpt", url=endpoint, token=chat_client))

        async def lookup(query):
            reply = await pool.call("chatgpt", "tool_search", {"query": query})
            assert not reply.isError
            return reply.structuredContent

        times = []
        cases = [
            ("Wie groß ist die Datei im Finder, in Bytes?", "get.file.size"),
            ("Bitte im Finder eine Datei umbenennen", "set.file.name"),
            (
                "Sind im offenen TextEdit-Dokument noch Änderungen ungespeichert?",
                "get.document.modified",
            ),
            ("Wo findet der Termin in meinem Apple-Kalender statt?", "get.event.location"),
        ]
        for q, expected in cases * 6:
            now = time.perf_counter_ns()
            response = await lookup(q)
            times.append((time.perf_counter_ns() - now) / 1e6)
            first = response["results"][0]
            assert response["platform"] == "macos" and response["discovery"]
            assert first["action_id"] == expected, (q, first)
            assert first["available"] is None and first["next_operation"] == "appcard.describe"
        print(
            "local authenticated MCP", times[0], statistics.median(times[4:]), sorted(times[4:])[18]
        )
        (site,) = (await lookup("Kleinanzeigen Nachrichten lesen"))["results"]
        assert site["arguments"]["card"] == "karten"
        assert site["functions"][0]["id"] == "nachrichten.lesen"
        assert site["functions"][0]["masks"]
        policy.permission_level = "ask"
        policy.automatic_operations = []
        (site,) = (await lookup("Kleinanzeigen Nachrichten lesen"))["results"]
        assert "functions" not in site


def test_broken_and_deleted_site_do_not_hide_healthy_neighbors(tmp_path):
    from kirabridge.browser import finding

    site = json.loads((finding.FOLDER / "github.json").read_text())
    (tmp_path / "github.json").write_text(json.dumps(site))
    (tmp_path / "torn.json").write_text("{")
    assert finding.find("GitHub", finding.functions(tmp_path))
    (tmp_path / "torn.json").unlink()
    assert finding.find("GitHub", finding.functions(tmp_path))


def test_partial_results_remain_catalog_only_and_never_relax_deletions(tmp_path, monkeypatch):
    store, _ = install(tmp_path, monkeypatch)
    assert not search.find(store, "Finder Datei gar nicht löschen")["results"]
    assert not search.find(store, "Finder unbekanntes Objekt löschen")["results"]
    assert not search.find(store, "Finder Datei keinesfalls entfernen")["results"]
    assert not search.find(store, "andere App", app="MissingApp")["results"]

    library.add(store, package.build(calculator()))
    monkeypatch.setattr(runtime, "host_platform", lambda: "windows")
    assert not search.find(store, "Im Windows-Rechner bitte nichts addieren")["results"]
    query = "Addiere bitte die Kosten für fünf Fahrkarten"
    assert not search.find(store, query, app="Unknown")["results"]
    partial = search.find(
        store, "Bitte die Kosten der Fahrkarten addieren", app="Rechner", catalog_only=True
    )
    assert partial["partial_match"]
    assert partial["results"][0]["action_id"] == "math.add"
    assert "partial" in partial["results"][0]["matched_in"]
    assert not search.exact_find(store, query, app="Rechner", catalog_only=True)["results"]
