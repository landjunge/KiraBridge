"""The search contract is offline. No browser, profile or form data is needed."""

import asyncio

import pytest

from kirabridge.browser import cards, finding, site_selection


def ask(request):
    return asyncio.run(cards.cards_list(None, request))


@pytest.mark.parametrize(
    ("request_", "last"),
    [
        ("Kleinanzeigen Preis meines lokalen Entwurfs ändern", "entwurf.aendern"),
        ("Kleinanzeigen delete my draft listing", "entwurf.loeschen"),
        ("Kleinanzeigen zeige meinen Entwurf", "entwurf.lesen"),
        ("Kleinanzeigen Entwurf für mein Fahrrad anzeigen, nicht veröffentlichen", "entwurf.lesen"),
        ("Kleinanzeigen Entwurf löschen oder ändern", "entwurf.lesen"),
    ],
)
def test_draft_menu_only_exposes_the_requested_branch(request_, last):
    result = ask(request_)
    steps = [card["karte"] for card in result["karten"]]
    assert steps == result["funktionen"][0]["ablauf"]
    assert steps == list(dict.fromkeys(["entwurf.liste", "entwurf.lesen", last]))
    if "advice" in result["funktionen"][0]:
        contract = result["funktionen"][0]["advice"]["contract"]
        assert contract["steps"] == steps
        if "step_contracts" in contract:
            assert [s["id"] for s in contract["step_contracts"]] == steps
            assert set(contract["result"]["outcomes"]) == set(steps)
    if last == "entwurf.lesen":
        assert result["funktionen"][0]["wirkung"] == "lesen"
        assert "entwurf.loeschen" not in repr(result)
    original = next(row for row in finding.functions() if row["id"] == "entwurf.verwalten")
    assert len(original["ablauf"]) == 4


def test_grouped_draft_projection_keeps_delete_out_of_a_read(monkeypatch):
    original = next(row for row in finding.functions() if row["id"] == "entwurf.verwalten")
    other = next(row for row in finding.functions() if row["id"] == "github.stand")
    catalog = finding.Catalog([original, other])
    monkeypatch.setattr(finding, "functions", lambda: catalog)
    result = ask("GitHub und Kleinanzeigen Entwurf lesen")
    assert "entwurf.lesen" in [card["karte"] for card in result["karten"]]
    assert "entwurf.loeschen" not in repr(result)


def test_map_read_never_suggests_capturing_as_part_of_a_read():
    result = ask("schablone.karte")
    assert [c["karte"] for c in result["karten"]] == ["schablone.karte"]
    assert result["funktionen"][0]["separat"] == [
        {"karte": "schablone.erfassen", "wirkung": "schreiben"}
    ]
    assert ask("schablone.erfassen")["karten"][0]["wirkung"] == "schreiben"


@pytest.mark.parametrize(
    "query",
    [
        "Welche Schaltflächen sind hier sichtbar?",
        "Kleinanzeigen Schablone sichtbare Schaltflächen browser sehen",
        "Show me the clickable buttons on this page",
    ],
)
def test_look_at_buttons_is_not_overlay_state(query):
    assert [c["karte"] for c in ask(query)["karten"]] == ["browser.sehen"]
    assert not finding.controls_request("Bitte keine sichtbaren Schaltflächen lesen")
    assert not finding.controls_request("Klicke alle sichtbaren Schaltflächen")
    assert not finding.controls_request("Zeige sichtbare Schaltflächen auf fremd.invalid")


def test_missing_site_never_disables_host_validation(monkeypatch):
    only = finding.Catalog([row for row in finding.functions() if row["website"] == "github"])
    monkeypatch.setattr(finding, "functions", lambda: only)
    assert ask("GitHub und eBay Status")["nicht_verfuegbar"] == ["ebay"]
    for domain in ("github.xyz", "github.com.au", "github.hostile.com"):
        result = ask(f"{domain} und eBay Status")
        assert not result["karten"] and not result.get("funktionen")


def test_suggestions_carry_the_selected_states_and_original_effect():
    response = ask("Ändere den Preis auf Kleinanzeigen")
    hit = response["funktionen"][0]
    assert hit["website"] == "kleinanzeigen" and hit["funktion"] == "anzeigen.bearbeiten"
    original = next(row for row in finding.functions() if row["id"] == hit["funktion"])
    assert hit["wirkung"] == original["wirkung"] == "freigabe"
    assert hit["geprueft"] == original["geprueft"]
    assert [c["karte"] for c in response["karten"]] == original["ablauf"]
    assert hit["masken"] == original["masken"]
    assert [ref["zustand"] for ref in hit["masken"]] == ["meine-anzeigen", "anzeige-formular"]
    form = hit["masken"][1]
    assert form["karte"] == "p-anzeige-aufgeben-schritt2" and "preis" in form["anker"]
    assert "masken" not in ask("Discord Status")["funktionen"][0]


def test_grouped_search_keeps_maps_on_the_right_website():
    answer = ask("Kleinanzeigen und Discord Nachrichten lesen")
    sites = {row["website"]: row for row in answer["funktionen"]}
    assert sites["kleinanzeigen"]["masken"][0]["karte"] == "m-nachrichten"
    assert "masken" not in sites["discord"]


def test_only_symbolic_references_are_forwarded():
    entry = next(row for row in finding.functions() if row["id"] == "nachrichten.lesen")
    ref = entry["masken"][0]

    def show(**overrides):
        return site_selection.function_result({**entry, "masken": [{**ref, **overrides}]})

    assert show(name="test", relativ=[0, 0, 1, 1], url="example.invalid")["masken"] == [ref]
    for bad in [
        {"host": "another.invalid"},
        {"karte": "https://example.invalid"},
        {"version": True},
        {"sha256": "short"},
        {"anker": ["a", "123456"]},
        {"anker": ["text", "name@example.invalid"]},
    ]:
        assert "masken" not in show(**bad)


@pytest.mark.parametrize(
    "request_",
    [
        "Auf Kleinanzeigen die Anzeige nicht löschen",
        "Don't send anything on Discord",
        "Don't search on eBay or Quoka",
        "Kleinanzeigen und Discord nichts senden",
        "Keine Anzeige aufgeben",
    ],
)
def test_negation_never_falls_back_to_positive_actions(request_):
    response = ask(request_)
    assert not response["genau"] and not response["karten"]
    assert not response.keys() & {"funktionen", "auch_moeglich", "zur_wahl", "vorhanden"}


def test_draft_does_not_offer_publication_as_an_alternative():
    response = ask("Auf Kleinanzeigen die Anzeige ausfüllen ohne sie zu veröffentlichen")
    assert [f["funktion"] for f in response["funktionen"]] == ["anzeige.ausfuellen"]
    assert "auch_moeglich" not in response
    assert "zur_wahl" not in response
    assert all(c["wirkung"] != "freigabe" for c in response["karten"])
