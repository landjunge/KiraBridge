"""Finding a function of a website from an everyday sentence, with the file from the App Atlas."""

import asyncio

import pytest

from kirabridge.browser import cards, finding


def test_every_step_is_a_card_and_a_release_is_asked_after():
    found = finding.functions()
    assert found
    for entry in found:
        assert set(entry["ablauf"]) <= set(cards.CARDS), entry["id"]
        effects = {cards.CARDS[n]["wirkung"] for n in entry["ablauf"]}
        assert ("freigabe" in effects) == (entry["wirkung"] == "freigabe"), entry["id"]


@pytest.mark.parametrize(
    "request_, function",
    [
        ("wer hat mir geschrieben", "nachrichten.lesen"),
        ("neue Anzeige einstellen", "anzeige.neu"),
        ("delete my ad", "anzeigen.entfernen"),
        ("Preis ändern", "anzeigen.bearbeiten"),
        ("PREIS AENDERN bitte, billiger", "anzeigen.bearbeiten"),
        ("ist die Anzeige online", "anzeigen.liste"),
        ("auf Nachricht antworten", "nachrichten.antworten"),
        ("Lösch die Anzeige vom Sofa", "anzeigen.entfernen"),
        ("Lösch den Entwurf mit dem Sofa", "entwurf.verwalten"),
        ("Die Anzeige läuft morgen ab, lass sie weiterlaufen", "anzeigen.verlaengern"),
        ("Find me a used guitar under 200", "angebote.suchen"),
        ("Ich will ein iPhone kaufen", "angebote.suchen"),
        ("Günstige Angebote für ein Tablet", "angebote.suchen"),
        ("Antworte auf das Angebot vom Käufer", "nachrichten.antworten"),
        ("Such auf Kleinanzeigen eine Gitarre bis 100 Euro", "suche.schnaeppchen"),
        ("Sag Bescheid, wenn ein günstiges Fahrrad auftaucht", "suche.schnaeppchen"),
        ("Stell mein altes iPhone zum Verkauf ein", "anzeige.neu"),
        ("Mach den Preis vom iPhone billiger", "anzeigen.bearbeiten"),
    ],
)
def test_everyday_sentences(request_, function):
    assert finding.find(request_)[0]["id"] == function


def test_what_is_not_offered_is_not_found():
    for request_ in ("Wie wird das Wetter?", "Spiel Musik ab", "", "?!", "der die das"):
        assert finding.find(request_) == []


def test_the_answer_carries_the_steps_with_what_they_take(tmp_path):
    desk = cards.Desk(tmp_path)

    def ask(text):
        return asyncio.run(desk.run("karten", {"suche": text}))

    answer = ask("Hat mir jemand geschrieben?")
    assert answer["ok"] and answer["genau"]
    assert [c["karte"] for c in answer["karten"]] == answer["funktionen"][0]["ablauf"]
    assert [c["karte"] for c in answer["karten"]] == ["anfragen.liste"]
    assert answer["funktionen"][0]["separat"] == [
        {"karte": "anfragen.lesen", "wirkung": "bedienen"}
    ]
    conversation = ask("anfragen.lesen")
    assert conversation["karten"][0]["angaben"]["anfrage"]["noetig"]
    assert conversation["funktionen"][0]["wirkung"] == "bedienen"
    assert len(str(answer)) < 4000
    nothing = ask("Wie wird das Wetter?")
    assert not nothing["genau"] and not nothing["karten"]
    assert set(nothing["vorhanden"]) == set(cards.CARDS)
    # The name of a card still leads to it.
    assert "freigabe.stand" in [c["karte"] for c in ask("freigabe.stand")["karten"]]
