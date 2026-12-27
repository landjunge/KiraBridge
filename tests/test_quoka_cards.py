"""The Quoka cards as a caller uses them. Nothing reaches Quoka, Chrome or the clipboard."""

import asyncio
import json
from pathlib import Path

import pytest

from kirabridge.browser import cards, finding, quoka


@pytest.fixture
def desk(tmp_path):
    made = cards.Desk(tmp_path)
    made.opened, made.copied = [], []
    made.open_link = made.opened.append
    made.copy = lambda text: made.copied.append(text) or True
    return made


def ask(desk, card, **params):
    return asyncio.run(desk.run(card, params))


def test_pages_and_ads_open_and_nothing_else(desk):
    assert ask(desk, "quoka.oeffnen")["link"] == "https://www.quoka.de/"
    assert ask(desk, "quoka.oeffnen", ort="Meine Anzeigen")["link"].endswith("/my-articles")
    ad = "https://www.quoka.de/anzeigen/sport-wellness/teile/anzeige/erste-hilfe-tasche/d4ig53.html"
    assert ask(desk, "quoka.oeffnen", ort=f"{ad}?utm=x#a")["link"] == ad
    count = len(desk.opened)
    for wrong in (
        "Lagerfeuer",
        ad.replace("www.quoka.de", "evil.example"),
        ad.replace("quoka.de", "quoka.de.evil.example"),
        ad.replace("https", "http"),
        f"{ad}\nhttps://evil.example",
        "https://www.quoka.de/Account/Login",
    ):
        assert not ask(desk, "quoka.oeffnen", ort=wrong)["ok"], wrong
    assert len(desk.opened) == count
    for words, place in quoka.OTHER_WORDS.items():
        assert place in quoka.PLACES and words == quoka.fold(words)


@pytest.mark.parametrize(
    ("given", "path"),
    [
        ({"suche": "Gibson & Fender"}, "?q=Gibson+%26+Fender"),
        ({"suche": "gitarre", "rubrik": "Musik"}, "hobby-freizeit/musik-equipment/?q=gitarre"),
        (
            {"suche": "gitarre", "stadt": "Köln", "bundesland": "Nordrhein-Westfalen"},
            "nordrhein-westfalen/koeln/?q=gitarre",
        ),
        (
            {"rubrik": "alles Mögliche", "verschenken": "ja"},
            "alles-moegliche/?pricetype=zu+verschenken",
        ),
        ({"stadt": "München", "bundesland": "Bayern"}, "bayern/muenchen/"),
    ],
)
def test_a_search_uses_quokas_own_addresses(desk, given, path):
    answer = ask(desk, "quoka.suchen", **given)
    assert answer["link"] == f"https://www.quoka.de/anzeigen/{path}"
    assert desk.opened == [answer["link"]]


@pytest.mark.parametrize(
    "given",
    [
        {},
        {"suche": "x" * 101},
        {"suche": "Sofa", "rubrik": "Möbelhaus"},
        {"suche": "Sofa", "stadt": "Köln"},
        {"suche": "Sofa", "stadt": "Wien", "bundesland": "Wien"},
        {"suche": "Sofa", "verschenken": "vielleicht"},
    ],
)
def test_a_search_that_cannot_be_right_opens_nothing(desk, given):
    assert not ask(desk, "quoka.suchen", **given)["ok"]
    assert not desk.opened


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("Sofa, siehe www.mein-shop.de", "Link"),
        ("Bilder auf meinshop.de ansehen", "Link"),
        ("Schreib an max@example.org", "E-Mail"),
        ("Ruf an: 0171 234 56 78", "Telefon"),
        ("Am besten per WhatsApp", "Messenger"),
    ],
)
def test_contact_data_in_an_ad_is_named_and_the_text_stays_as_written(desk, text, named):
    answer = ask(desk, "quoka.text", text=text)
    assert answer["ok"] and any(named in line for line in answer["beanstandet"])
    assert desk.copied == [text] and answer["veroeffentlicht"] is False
    assert ask(desk, "quoka.text", text=text, art="nachricht")["beanstandet"] == []


@pytest.mark.parametrize(
    "text",
    [
        "Diamant Herrenrad, 28 Zoll, 3 Gänge, 120 Euro VB",
        "Golf, Baujahr 2009, 120.000 km, 1.200,00 Euro, Maße 0,75 x 1,20 m",
        "Signalhorn und Lampe. Abholung in Köln.Bitte melden",
    ],
)
def test_an_ordinary_ad_is_not_faulted(desk, text):
    assert ask(desk, "quoka.text", text=text)["beanstandet"] == []


def test_a_text_needs_words_and_a_known_kind(desk):
    assert ask(desk, "quoka.text", text="Sofa")["beanstandet"]
    assert not ask(desk, "quoka.text", text="  ")["ok"]
    assert not ask(desk, "quoka.text", text="Sofa grau", art="gedicht")["ok"]
    assert desk.copied == ["Sofa"]
    desk.copy = lambda text: False
    assert "nicht erreichbar" in ask(desk, "quoka.text", text="Sofa grau")["hinweis"]


def test_the_limits_name_reason_costs_and_a_way_out(desk):
    answer = ask(desk, "quoka.grenzen")
    assert all(answer[k] for k in ("nicht_moeglich", "grund", "regeln", "kostet", "stattdessen"))
    assert not desk.opened and not desk.copied


def test_every_function_leads_to_cards_that_exist():
    site = json.loads((Path(quoka.__file__).parent / "sites" / "quoka.json").read_text("utf-8"))
    used = {step for f in site["funktionen"] for step in f["ablauf"]}
    assert used == {name for name in cards.CARDS if name.startswith("quoka.")}
    assert all(cards.without_browser(name) for name in used)


@pytest.mark.parametrize(
    ("request_", "function"),
    [
        ("Öffne meine Anzeigen bei Quoka", "quoka.oeffnen"),
        ("Such auf Quoka nach einem Sofa in Köln", "quoka.suchen"),
        ("Schreib mir einen Anzeigentext für Quoka", "quoka.text"),
        ("Lies mir meine Quoka-Nachrichten vor", "quoka.grenzen"),
        ("Was kostet eine Anzeige bei Quoka?", "quoka.grenzen"),
        ("Quoka", "quoka.oeffnen"),
    ],
)
def test_everyday_sentences_find_the_function(request_, function):
    assert finding.find(request_)[0]["id"] == function
