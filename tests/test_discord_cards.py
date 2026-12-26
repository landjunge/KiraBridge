"""The Discord cards as a caller uses them. Nothing reaches Discord, Chrome or the clipboard."""

import asyncio
import json
import sys
import time
import urllib.error
from pathlib import Path

import pytest

from kirabridge.browser import cards, discord, finding, handover, service

LINK = "https://discord.com/channels/123456789012345678/234567890123456789"


@pytest.fixture
def desk(tmp_path):
    made = cards.Desk(tmp_path)
    made.opened, made.copied = [], []
    made.open_link = made.opened.append
    made.copy = lambda text: made.copied.append(text) or True
    return made


def ask(desk, card, **params):
    return asyncio.run(desk.run(card, params))


def test_a_place_is_kept_opened_by_name_and_forgotten(desk):
    assert ask(desk, "discord.orte")["orte"] == []
    kept = ask(desk, "discord.merken", name="Ankündigungen", link=LINK + "/345678901234567890")
    assert kept["ok"] and kept["neu"] and kept["link"] == LINK  # the message in the link is dropped
    assert ask(desk, "discord.merken", name="ankündigungen", link=LINK)["neu"] is False
    assert ask(desk, "discord.oeffnen", ort="#ankündigungen")["ok"]
    assert ask(desk, "discord.oeffnen")["geoeffnet"] == "Startseite"
    assert desk.opened == [LINK, discord.HOME]
    assert ask(desk, "discord.vergessen", ort="Ankündigungen")["ok"]
    assert ask(desk, "discord.orte")["orte"] == []


def test_a_name_the_person_gave_wins_over_the_words_for_home(desk):
    for name in ("Home", "Freunde"):
        ask(desk, "discord.merken", name=name, link=LINK)
        assert ask(desk, "discord.oeffnen", ort=name)["link"] == LINK
        assert ask(desk, "discord.vergessen", ort=name)["ok"]
        assert ask(desk, "discord.oeffnen", ort=name)["link"] == discord.HOME


def test_a_chrome_that_does_not_start_leaves_the_clipboard_alone(desk):
    def refuse(link):
        raise discord.Refused("chrome_fehlt", "Google Chrome ließ sich nicht starten.")

    desk.open_link = refuse
    answer = ask(desk, "discord.nachricht", text="Hallo", ort=LINK)
    assert answer["fehler"] == "chrome_fehlt" and desk.copied == []


def test_a_chrome_that_keeps_running_is_not_ended(monkeypatch, tmp_path):
    mark = tmp_path / "alive"
    code = f"import time,pathlib; time.sleep(1.5); pathlib.Path({str(mark)!r}).touch()"
    monkeypatch.setattr(service, "chrome_command", lambda: [sys.executable, "-c", code])
    monkeypatch.setattr(handover, "START_SECONDS", 0.2)
    handover.open_link(LINK)
    until = time.monotonic() + 15
    while not mark.exists() and time.monotonic() < until:
        time.sleep(0.1)
    assert mark.exists()
    monkeypatch.setattr(handover, "START_SECONDS", 15)
    monkeypatch.setattr(service, "chrome_command", lambda: [sys.executable, "-c", "exit(3)"])
    with pytest.raises(discord.Refused):
        handover.open_link(LINK)


def test_a_card_asked_by_its_name_is_the_answer(desk):
    for name in cards.CARDS:
        assert name in [c["karte"] for c in ask(desk, "karten", suche=name)["karten"]], name


def test_an_unknown_or_ambiguous_place_opens_nothing(desk):
    ask(desk, "discord.merken", name="Hilfe deutsch", link=LINK)
    ask(desk, "discord.merken", name="Hilfe englisch", link=LINK[:-1] + "0")
    assert ask(desk, "discord.oeffnen", ort="Hilfe")["fehler"] == "mehrdeutig"
    assert ask(desk, "discord.nachricht", text="Hallo", ort="Technik")["fehler"] == "ort_unbekannt"
    changed = ask(desk, "discord.merken", name="Hilfe deutsch", link=discord.HOME)
    assert changed["fehler"] == "name_vergeben"
    assert desk.opened == desk.copied == []


@pytest.mark.parametrize(
    "link",
    [
        "https://discord.com.example.org/channels/@me",
        "https://discord.com@example.org/channels/@me",
        "http://discord.com/channels/@me",
        "https://discord.com/oauth2/authorize?client_id=1",
        "https://discord.com/channels/123456789012345678/../../login",
        "https://discord.com/channels/@me -a Terminal",
        "javascript:alert(1)",
        "--incognito",
    ],
)
def test_only_links_of_places_are_taken(desk, link):
    assert ask(desk, "discord.merken", name="x", link=link)["fehler"] == "link_falsch"
    assert not ask(desk, "discord.oeffnen", ort=link)["ok"]
    assert desk.opened == []


def test_a_message_is_laid_ready_and_never_called_sent(desk):
    ask(desk, "discord.merken", name="Allgemein", link=LINK)
    text = "Hallo @everyone, Grüße aus Łódź 😀\n\nVersion 2 ist da."
    answer = ask(desk, "discord.nachricht", text=text, ort="allgemein")
    assert answer["ok"] and answer["gesendet"] is False and answer["in_zwischenablage"]
    assert desk.copied == [text] and desk.opened == [LINK]
    assert "@everyone" in answer["achtung"]
    desk.copy = lambda _: False
    assert "'text'" in ask(desk, "discord.nachricht", text="Hallo")["hinweis"]
    assert not ask(desk, "discord.nachricht", text="  \n ")["ok"]


def test_a_long_text_comes_in_parts_that_fit_and_lose_nothing(desk):
    text = "\n\n".join(f"Absatz {n}: " + "Wort 😀 " * 60 for n in range(12))
    pieces = discord.parts(text)
    assert len(pieces) > 1 and max(map(discord.length, pieces)) <= discord.LIMIT
    assert " ".join(pieces).split() == text.split()
    assert "".join(discord.parts("x" * 4001)) == "x" * 4001
    assert [discord.length(p) for p in discord.parts("😀" * 1500)] == [2000, 1000]
    second = ask(desk, "discord.nachricht", text=text, teil=2)
    assert second["teil"] == 2 and desk.copied == [pieces[1]]
    assert ask(desk, "discord.nachricht", text=text, teil=99)["fehler"] == "teil_falsch"


def status(indicator, component):
    return {
        "page": {"updated_at": "2026-12-26T12:00:00Z"},
        "status": {"indicator": indicator},
        "components": [
            {"name": "API", "status": component},
            {"name": "CDN", "status": "operational"},
        ],
        "incidents": [],
        "scheduled_maintenances": [],
    }


def test_the_state_names_what_is_broken_and_admits_not_knowing(desk, monkeypatch):
    monkeypatch.setattr(discord, "fetch_status", lambda: status("none", "operational"))
    assert (a := ask(desk, "discord.stand"))["zustand"] == "läuft" and a["gestoert"] == []
    monkeypatch.setattr(discord, "fetch_status", lambda: status("major", "major_outage"))
    assert ask(desk, "discord.stand")["gestoert"] == [{"dienst": "API", "zustand": "gestört"}]

    def away():
        raise urllib.error.URLError("weg")

    for broken in (away, lambda: {"status": {}}):
        monkeypatch.setattr(discord, "fetch_status", broken)
        assert ask(desk, "discord.stand")["fehler"] == "status_unbekannt"


def test_works_without_chrome_and_without_a_service(tmp_path):
    (tmp_path / service.starter(tmp_path).name).write_text("")  # Chrome set up, but closed

    def call(card, **params):
        return asyncio.run(service.call(card, params, home=tmp_path))

    assert call("discord.merken", name="Test", link=LINK)["ok"]
    assert call("discord.orte")["orte"][0]["name"] == "Test"
    assert call("karten", suche="Ist Discord down?")["funktionen"][0]["funktion"] == "discord.stand"
    assert call("browser.stand")["fehler"] == "chrome_nicht_verbunden"
    assert json.loads((tmp_path / "discord-orte.json").read_text("utf-8"))["next"] == 2


# Nine rounds of thirty everyday requests, each written before its first try. The words alone put
# 22 of the last, unseen thirty first; that is why an answer names every function of the website.
REQUESTS = [
    line.split("|")
    for line in (Path(__file__).parent / "fixtures" / "discord_requests.txt")
    .read_text("utf-8")
    .splitlines()
]


def discord_step(function):
    return "discord." + function


def test_everyday_sentences(desk):
    first, absent = 0, []
    for wanted, request in REQUESTS:
        answer = ask(desk, "karten", suche=request)
        shown = [f["ablauf"] for f in answer.get("funktionen", answer.get("zur_wahl"))]
        first += "funktionen" in answer and discord_step(wanted) in shown[0]
        if discord_step(wanted) not in {*sum(shown, []), *answer.get("auch_moeglich", {})}:
            absent.append(request)
    assert len(REQUESTS) == 270 and not absent
    assert first >= 255  # 259 when this was written


def test_an_answer_names_every_function_of_the_named_website(desk):
    # The words put this one in the wrong place; the right one is there all the same.
    answer = ask(desk, "karten", suche="Schreib Ben auf Discord, falls er geantwortet hat")
    shown = {f["funktion"] for f in answer["funktionen"]}
    first_steps = {f["ablauf"][0] for f in finding.named("discord") if f["id"] not in shown}
    assert first_steps == set(answer["auch_moeglich"])
    assert "auch_moeglich" not in ask(desk, "karten", suche="Wer hat mir geschrieben?")


def test_an_unclear_request_gets_the_functions_to_choose_from(desk):
    answer = ask(desk, "karten", suche="Discord Quastenflosser")
    assert answer["ok"] and not answer["genau"] and answer["karten"] == []
    assert len(answer["zur_wahl"]) == 5
    assert all(set(f["ablauf"]) <= set(cards.CARDS) for f in answer["zur_wahl"])
    assert "zur_wahl" not in ask(desk, "karten", suche="Quastenflosser")


def test_a_named_website_wins_and_an_unnamed_request_stays_where_it_was():
    assert finding.find("Antworte auf Kleinanzeigen")[0]["website"] == "kleinanzeigen"
    assert {f["website"] for f in finding.find("Antworte auf Discord")} == {"discord"}
    assert finding.find("Wer hat mir geschrieben?")[0]["id"] == "nachrichten.lesen"
