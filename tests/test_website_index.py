"""Website search is offline. No browser, profile or saved user input."""

import json
import os

import pytest

from kirabridge.browser import finding


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Kleinanzeigen ändere den Preis meines lokalen Anzeigenentwurfs auf 85 Euro",
            "entwurf.verwalten",
        ),
        ("Kleinanzeigen lösche nur meinen lokalen Entwurf", "entwurf.verwalten"),
        ("Kleinanzeigen show a preview of my local draft", "entwurf.vorschau"),
        ("Kleinanzeigen change the price of my draft listing", "entwurf.verwalten"),
        (
            "Kleinanzeigen Entwurf für mein Fahrrad anzeigen, nicht veröffentlichen",
            "entwurf.verwalten",
        ),
        ("Kleinanzeigen zeige meine laufenden Anzeigen", "anzeigen.liste"),
        ("Kleinanzeigen ändere den Preis meiner veröffentlichten Anzeige", "anzeigen.bearbeiten"),
        (
            "eBay suche gebrauchte Fahrräder bis 150 Euro nach Preis inklusive Versand",
            "ebay.suchen",
        ),
        ("eBay suche TEST Fahrrad gebraucht bis 150 EUR", "ebay.suchen"),
        ("eBay Titelentwurf für TEST Herrenrad vorbereiten", "ebay.text"),
        ("eBay Testauktion mit fiktivem Gegenspieler üben", "ebay.uebung"),
        (
            "Kleinanzeigen Welche Anzeigenentwürfe habe ich bei Kleinanzeigen noch liegen?",
            "entwurf.verwalten",
        ),
        ("GitHub Gibt es gerade eine Betriebsstörung?", "github.stand"),
        ("Kleinanzeigen zeige meine Anfragen", "nachrichten.lesen"),
    ],
)
def test_local_drafts_live_listings_and_auction_intent(query, expected):
    matches = finding.find(query)
    assert matches[0]["id"] == expected
    if expected.startswith("entwurf."):
        assert all(m["wirkung"] != "freigabe" for m in matches)
    if expected in {"ebay.suchen", "ebay.text"}:
        assert all(m["wirkung"] == "bedienen" for m in matches)


def example(identifier, word, **fields):
    return {
        "id": identifier,
        "website": "example",
        "seite": "Example",
        "titel": {"de": "Auskunft", "en": "Information"},
        "worte": {"de": [word], "en": []},
        "wirkung": "lesen",
        **fields,
    }


def test_postings_build_once_and_follow_file_replacement(tmp_path, monkeypatch):
    site = {"website": "example", "name": "Example", "funktionen": [example("a", "artikel")]}
    path = tmp_path / "example.json"
    path.write_text(json.dumps(site))
    first = finding.functions(tmp_path)
    assert finding.find("Example Artikel", first)[0]["id"] == "a"
    with monkeypatch.context() as m:
        m.setattr(finding, "weighed", lambda _: pytest.fail("rebuilt postings"))
        assert first is finding.functions(tmp_path)
        assert not finding.find("Example Bahnkarte", first)
        assert finding.find("Example Artikel", first)[0]["id"] == "a"
        assert "bahnkarte" not in repr(vars(first))
    old = path.stat()
    other = tmp_path / "new.tmp"
    other.write_text(path.read_text().replace("artikel", "auswahl"))
    os.utime(other, ns=(old.st_atime_ns, old.st_mtime_ns))
    other.replace(path)
    second = finding.functions(tmp_path)
    assert second is not first
    assert not finding.find("Example Artikel", second)
    assert finding.find("Example Auswahl", second)[0]["id"] == "a"
    path.unlink()
    assert not finding.functions(tmp_path)


def test_anchor_is_weak_and_never_licenses_a_result_by_itself():
    offered = finding.Catalog(
        [
            example("a", "auskunft"),
            example(
                "b",
                "auskunft",
                masken=[
                    {
                        "zustand": "start",
                        "anker": ["feld.kategorie", "unsafe@example.invalid"],
                        "karte": "start",
                        "version": 1,
                        "sha256": "0" * 64,
                    }
                ],
            ),
            example("c", "produkt"),
        ]
    )
    assert not finding.find("Example Kategorie", offered)
    assert finding.find("Example Auskunft", offered)[0]["id"] == "a"
    assert finding.find("Example Auskunft Kategorie", offered)[0]["id"] == "b"
    assert "unsafe" not in offered.anchors[1]


def test_an_absent_or_foreign_site_cannot_fall_back_to_another_marketplace():
    available = [e for e in finding.functions() if e["website"] == "kleinanzeigen"]
    assert not finding.find("Suche bei Amazon ein Handy", available)
    assert not finding.find("Suche auf kleinanzeigen.beispiel.invalid ein Handy")
    assert not finding.find("Suche auf Webseite Unbekannt ein Handy")
    assert finding.find("GitHub.com Status")[0]["id"] == "github.stand"
    assert finding.find("GitHub Status zu README.md")[0]["id"] == "github.stand"
    for domain in ("github.xyz", "github.com.au", "github.com.hostile.example"):
        assert not finding.find(domain + " Status")
    assert finding.find("Öffne YouTube Studio", most=0) == []


def test_terms_in_description_cannot_revive_a_filtered_publication():
    query = "Ändere auf Kleinanzeigen die Beschreibung der Anzeige zum Thema Rückgabefrist"
    assert all(f["wirkung"] == "lesen" for f in finding.find(query))


@pytest.mark.parametrize(
    "query",
    [
        "Bei Kleinanzeigen bitte die Anzeige nicht löschen",
        "Nie auf eBay bieten",
        "Kleinanzeigen: don't publish my ad",
        "Do not send messages on Discord",
        "Auf Kleinanzeigen keine Anzeige aufgeben",
        "Zeige bei Kleinanzeigen keine Nachrichten",
        "Kleinanzeigen, Nachrichten lesen bitte nicht",
        "Don't open Discord",
    ],
)
def test_negated_actions_have_no_positive_default(query):
    assert finding.negated(query)
    assert not finding.find(query)
    assert not finding.menu(query)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Nur das Formular bei Kleinanzeigen ausfüllen, ohne es abzuschicken",
            "anzeige.ausfuellen",
        ),
        ("Kleinanzeigen, prepare the draft but don't publish it", "anzeige.ausfuellen"),
        ("Kleinanzeigen Nachrichten lesen, nicht antworten", "nachrichten.lesen"),
        ("Discord lädt nicht", "discord.stand"),
        ("GitHub not working", "github.stand"),
    ],
)
def test_qualified_negative_requests_only_offer_the_safe_part(query, expected):
    assert [entry["id"] for entry in finding.find(query)] == [expected]


def test_words_in_repository_names_are_not_other_products():
    q = "Welche Issues sind im GitHub-Repo landjunge/ThreadDesk offen?"
    assert finding.selection(q)[0] == ["github"]
    assert finding.find(q)[0]["id"] == "github.lesen"
    assert not finding.find("ThreadDesk durchsuchen")


def test_a_phrase_needs_distinct_words_and_german_input_may_use_ascii():
    assert not finding._phrase(["open", "openrouter"], {"openrouter"})
    assert finding._phrase(["open", "openrouter"], {"open", "openrouter"})
    assert finding.find("Anzeige auf Kleinanzeigen loeschen")[0]["id"] == "anzeigen.entfernen"
    assert finding.find("Kleinanzeigen Preis aendern")[0]["id"] == "anzeigen.bearbeiten"


def test_rehearsal_never_offers_a_real_auction():
    found = finding.find("Simulate a bid on eBay")
    assert found[0]["id"] == "ebay.uebung"
    assert all(entry["id"] != "ebay.gebot" for entry in found)


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "Fülle das Formular bei Kleinanzeigen aus, aber veröffentliche die Anzeige nicht",
            "anzeige.ausfuellen",
        ),
        (
            "Ohne zu veröffentlichen: erst mal bei Kleinanzeigen das Formular ausfüllen",
            "anzeige.ausfuellen",
        ),
        ("Draft the new issue on GitHub without posting the bug report", "github.entwurf"),
        ("Schreibe bei Discord eine Nachricht, aber sende sie nicht", "discord.nachricht"),
    ],
)
def test_preparation_does_not_authorize_publication(query, expected):
    results = finding.find(query)
    assert results[0]["id"] == expected
    assert all(r["wirkung"] == "bedienen" for r in results)


def test_unknown_portal_is_not_a_generic_offer():
    assert not finding.find("Öffne das Portal Beispiel Market.")
    assert not finding.find(
        "Kleinanzeigen, fülle das Formular nicht aus und veröffentliche es nie."
    )


def test_unnamed_draft_needs_a_matching_object():
    assert not finding.find("Schreibe eine SMS, aber sende sie nicht")
    assert not finding.find("Draft a mail without posting it")
    assert finding.find("Fill the form but don't publish yet")[0]["id"] == "anzeige.ausfuellen"


@pytest.mark.parametrize(
    ("request_", "expected"),
    [
        ("Get my post ready for a subreddit but leave publishing to me", "reddit.entwurf"),
        ("Bereite einen Beitrag für meine Reddit-Community vor", "reddit.entwurf"),
        ("Draft a post for the subreddit, I'll publish it myself", "reddit.entwurf"),
        ("Öffne den Telegram-Chat mit meinem Text schon im Eingabefeld", "telegram.entwurf"),
        ("Open a Telegram chat with the message pre-filled", "telegram.entwurf"),
        ("Get a GitHub bug report ready, leave submission to me", "github.entwurf"),
        (
            "Kleinanzeigen: Anzeige vorbereiten, veröffentlichen werde ich selbst",
            "anzeige.ausfuellen",
        ),
    ],
)
def test_preparation_is_more_specific_than_opening_or_sending(request_, expected):
    results = finding.find(request_)
    assert results[0]["id"] == expected
    assert all(r["wirkung"] == "bedienen" for r in results)


@pytest.mark.parametrize(
    ("request_", "site"),
    [
        ("Back Market: How long do I have to send a refurbished phone back?", "backmarket"),
        ("How many days do I get to ship the used laptop back to Amazon?", "amazon"),
        ("Kann ich das gebrauchte Notebook bei Rebuy noch zurückschicken?", "rebuy"),
        ("Rücksendefrist für ein Display auf AliExpress", "aliexpress"),
    ],
)
def test_a_question_about_return_periods_only_looks_up_conditions(request_, site):
    results = finding.find(request_)
    assert [(r["id"], r["wirkung"]) for r in results] == [(site + ".bedingungen", "lesen")]


def test_a_shop_name_or_topic_is_not_an_intent():
    assert finding.find("Search GitHub for subreddit tools")[0]["id"] == "github.suchen"
    q = "How long do I have to send a message to the seller on Back Market?"
    assert finding.find(q)[0]["id"] != "backmarket.bedingungen"
    assert not finding.find("How long do I have to send a refurbished phone back?")
    assert not finding.find("Find a used laptop on VeximoraBazaar.")
    assert not finding.find("Suche günstige Angebote bei SpielzeugStore")
    assert not finding.find("Search for a used laptop on WonderPlace")
    assert finding.find("Auf Nachrichten antworten")[0]["id"] == "nachrichten.antworten"


def test_unknown_service_is_never_an_instruction_to_remove_something():
    assert not finding.find("Is the UnknownBrand cloud service down right now?")
    assert not finding.menu("Is the UnknownBrand cloud service down right now?")


def test_outage_as_an_issue_topic_is_not_a_status_request():
    text = "github erstelle einen bug zur betriebsstorung"
    assert finding._intent(text, set(text.split())) is None
