"""Authenticated discovery and isolated browser card lookup for the RC101 cases."""

# ruff: noqa: F401, F811
from test_guarded_cli_input import chat_client
from test_mcp import http_bridge
from test_session_return import key_visible, literal_visible, visible

from kirabridge.browser import cards, finding
from kirabridge.mcp_gateway.client import MCPClientPool, Peer


async def test_product_routes(chat_client, key_visible, http_bridge, tmp_path, monkeypatch):
    from test_appcard_run import finder_card
    from test_appcard_search import install
    from test_macos_provider import provider

    install(tmp_path, monkeypatch, finder_card())
    bridge, *_ = key_visible
    monkeypatch.setattr(bridge, "macos", provider())
    policy = bridge.config.principals["chatgpt"]
    policy.capabilities.extend(
        [
            "accessibility.action",
            "agent.inspect",
            "agent.status",
            "threaddesk.read",
            "tollgate.budget.status",
            "fourallpass.show",
            "apps.launch",
            "windows.list",
        ]
    )
    policy.permission_level = "medium"
    bridge.config.threaddesk.dynamic_read_proxy = True
    _, endpoint = http_bridge
    async with MCPClientPool() as pool:
        await pool.connect(Peer("chatgpt", url=endpoint, token=chat_client))

        async def search(q):
            reply = await pool.call("chatgpt", "tool_search", {"query": q})
            assert not reply.isError, reply.content
            return reply.structuredContent

        for q in ["Welche Agenten arbeiten gerade?", "Welche Agenten-Terminals arbeiten gerade?"]:
            (hit,) = (await search(q))["results"]
            assert hit["route"]["tool"] == "agent_status", hit
        for q, name in [
            ("ThreadDesk Thread lesen", "get_thread"),
            ("ThreadDesk Arbeitsauftrag finden", "search_all"),
            ("Was steht in ThreadDesk an?", "list_threads"),
        ]:
            (hit,) = (await search(q))["results"]
            assert hit["route"]["tool"] == "threaddesk_dynamic_call", hit
            assert hit["route"]["arguments"]["name"] == name
        (hit,) = (await search("ThreadDesk Thread 2c58ca720475 lesen"))["results"]
        assert hit["route"]["arguments"]["arguments"] == {"id": "2c58ca720475"}
        hits = (await search("Welche Modelle und Preise gibt es in TollGate?"))["results"]
        assert {h["route"]["arguments"]["catalog_provider"] for h in hits} == {"openrouter", "groq"}
        assert all(h["route"]["tool"] == "agent_inventory" for h in hits)
        (hit,) = (await search("Wie hoch ist das Budget in TollGate?"))["results"]
        assert hit["operation"] == "tollgate.budget.status"
        result = await search("Öffne die 4AllPass App-Karte")
        assert not result["results"] and result["unavailable"]["app"] == "4AllPass"
        hit = (await search("Finder Datei löschen"))["results"][0]
        route = hit["route"]
        assert route["tool"] == "read_query"
        query = route["arguments"]["query"]
        assert query["operation"] == "appcard.describe"
        for key in ("card_id", "action_id"):
            assert query["arguments"][key] == hit[key]
        reply = await pool.call("chatgpt", route["tool"], route["arguments"])
        assert not reply.isError and hit["action_id"] in str(reply.structuredContent)
        policy.permission_level = "ask"
        policy.automatic_operations = []
        (hit,) = (await search("ThreadDesk Thread lesen"))["results"]
        assert hit["route"]["tool"] == "action_request"
        policy.capabilities = [x for x in policy.capabilities if x != "agent.inspect"]
        assert not (await search("Welche Agenten arbeiten gerade?"))["results"]


async def test_sites_are_separate(monkeypatch):
    offered = [f for f in finding.functions() if f["website"] in {"ebay", "quoka", "kleinanzeigen"}]
    monkeypatch.setattr(finding, "functions", lambda: offered)
    for q in [
        "Welche Agenten arbeiten gerade?",
        "Was steht in ThreadDesk an?",
        "Wie hoch ist das Budget in TollGate?",
        "Öffne die 4AllPass App-Karte",
        "Alibaba suchen",
    ]:
        assert not (await cards.cards_list(None, q))["karten"]
        assert not finding.menu(q) and not finding.find(q)
    result = await cards.cards_list(None, "Suche bei eBay, Quoka, Reverb, AliExpress und Alibaba")
    assert [f["funktion"] for f in result["funktionen"]] == ["ebay.suchen", "quoka.suchen"]
    assert result["nicht_verfuegbar"] == ["reverb", "aliexpress", "alibaba"]
    assert not result["genau"]
    options = await cards.cards_list(None, "eBay, Quoka, Reverb, AliExpress, Alibaba")
    assert set(options["zur_wahl"]) == {"ebay", "quoka"}
    assert not options["genau"] and not options["karten"]
