"""The eBay cards as a caller uses them. Nothing reaches eBay, Chrome or the clipboard; the only
auction that is bid on is the made-up one."""

import asyncio
import json
import time
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest

from kirabridge.browser import bidding, cards, ebay, finding, service
from kirabridge.browser.store import Refused

ITEM = "123456789012"


@pytest.fixture
def desk(tmp_path):
    made = cards.Desk(tmp_path)
    made.opened, made.copied, made.told = [], [], []
    made.open_link = made.opened.append
    made.copy = lambda text: made.copied.append(text) or True
    made.wind_up = lambda folder: None  # the tests are the clock
    return made


def ask(desk, card, **params):
    return asyncio.run(desk.run(card, params))


def later(seconds):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + seconds))


def due(desk, key="b1", **values):
    """As if the moment had come."""
    return bidding.orders(desk.folder).change(key, faellig=time.time() - 0.1, **values)


def tick(desk):
    return bidding.tick(
        desk.folder,
        open_link=desk.open_link,
        copy=desk.copy,
        notify=lambda *text: desk.told.append(text) or True,
    )


def practice(desk, limit="30", rival="20"):
    assert ask(desk, "ebay.uebung", hoechstgebot=limit, gegner=rival)["ok"]
    return bidding.Practice(desk.folder, "u1")


def finish(desk):
    auction = bidding.Practice(desk.folder, "u1")
    bidding.orders(desk.folder).change("b1", ende=time.time() - 0.1)
    auction.shelf.change("u1", ende=time.time() - 0.1)
    tick(desk)
    return ask(desk, "ebay.gebote")["auftraege"][0]


def own_bids(desk):
    bids = bidding.Practice(desk.folder, "u1").shelf.get("u1")["gebote"]
    return [b["limit"] for b in bids if b["wer"] == "ich"]


def test_pages_and_items_open_and_nothing_else(desk):
    assert ask(desk, "ebay.oeffnen")["link"] == "https://www.ebay.de/"
    assert ask(desk, "ebay.oeffnen", ort="Beobachtungsliste")["link"].endswith("/watchlist")
    assert ask(desk, "ebay.oeffnen", ort="Käufe")["geoeffnet"] == "Käufe"
    link = f"https://www.ebay.de/itm/Lego-8880/{ITEM}?hash=abc&_trkparms=x"
    assert ask(desk, "ebay.oeffnen", ort=link)["link"] == f"https://www.ebay.de/itm/{ITEM}"
    count = len(desk.opened)
    for wrong in (
        "Lagerfeuer",
        f"https://evil.example/itm/{ITEM}",
        f"https://www.ebay.de.evil.example/itm/{ITEM}",
        f"http://www.ebay.de/itm/{ITEM}",
        f"https://www.ebay.de/itm/{ITEM}\nhttps://evil.example",
    ):
        assert not ask(desk, "ebay.oeffnen", ort=wrong)["ok"], wrong
    assert len(desk.opened) == count
    for words, place in ebay.OTHER_WORDS.items():
        assert place in ebay.PLACES and words == ebay.fold(words)


def test_a_search_carries_its_filters(desk):
    answer = ask(
        desk, "ebay.suchen", suche="Lego & Technic", preis_bis="1.200,50", art="Auktion",
        zustand="gebraucht", sortierung="endet",
    )  # fmt: skip
    query = parse_qs(urlsplit(answer["link"]).query)
    assert query == {
        "_nkw": ["Lego & Technic"],
        "_udhi": ["1200.50"],
        "LH_Auction": ["1"],
        "LH_ItemCondition": ["3000"],
        "_sop": ["1"],
    }
    assert not ask(desk, "ebay.suchen", suche="x", preis_ab=20, preis_bis=10)["ok"]
    assert not ask(desk, "ebay.suchen", suche="x", art="tausch")["ok"]
    assert len(desk.opened) == 1


def test_a_text_is_laid_ready_and_never_sent(desk):
    answer = ask(desk, "ebay.text", text="  Rennrad\n Stahl ", art="Titel")
    assert answer["eingestellt"] is False and desk.copied == ["Rennrad Stahl"]
    assert ask(desk, "ebay.text", text="x" * 81, art="titel")["fehler"] == "zu_lang"
    assert ask(desk, "ebay.text", text="x" * 81)["ok"]
    assert not ask(desk, "ebay.text", text=" ")["ok"]
    assert len(desk.copied) == 2


@pytest.mark.parametrize(
    "text, amount",
    [("25,50", 2550), ("25.5", 2550), ("1.250", 125000), ("1.250,00 €", 125000), (30, 3000)],
)
def test_amounts(text, amount):
    assert bidding.cents(text) == amount


@pytest.mark.parametrize("text", ["", "-5", "25,505", "1,250.00", "20-30", "viel", "1e3", None])
def test_unclear_amounts_are_refused(text):
    with pytest.raises(Refused):
        bidding.cents(text)


def test_a_reminder_shows_everything_and_does_not_bid(desk):
    answer = ask(
        desk, "ebay.gebot_planen", artikel=ITEM, hoechstgebot="1.025,50", versand="4,99",
        ende=later(600), name="Rennrad",
    )  # fmt: skip
    assert answer["limit"] == "1.025,50 €" and answer["hoechstens_gesamt"] == "1.030,49 €"
    assert answer["waehrung"] == "EUR" and answer["artikel"] == ITEM
    assert answer["zustand"] == "geplant" and "kein Gebot" in answer["hinweis"]
    again = ask(desk, "ebay.gebot_planen", artikel=ITEM, hoechstgebot=9, ende=later(600))
    assert again["fehler"] == "schon_geplant"
    assert tick(desk) and desk.opened == []  # not yet
    due(desk)
    tick(desk)
    tick(desk)
    assert desk.opened == [f"https://www.ebay.de/itm/{ITEM}"]
    assert desk.copied == ["1025,50"] and len(desk.told) == 1
    assert ask(desk, "ebay.gebote")["auftraege"][0]["zustand"] == "erinnert"


def test_what_is_missing_or_late_is_not_planned(desk):
    for wrong in (
        {"hoechstgebot": 25, "ende": "heute Abend"},
        {"hoechstgebot": 25, "ende": later(30)},
        {"hoechstgebot": 25, "ende": later(-60)},
        {"hoechstgebot": 25, "ende": later(40 * 86400)},
        {"hoechstgebot": "ungefähr 25", "ende": later(600)},
        {"hoechstgebot": 0, "ende": later(600)},
        {"hoechstgebot": 25, "ende": later(600), "sekunden_vorher": 5},
        {"ende": later(600)},
    ):
        assert not ask(desk, "ebay.gebot_planen", artikel=ITEM, **wrong)["ok"], wrong
    assert bidding.orders(desk.folder).all() == []


def test_no_timer_no_order(desk):
    def refuse(folder):
        raise Refused("zeitgeber_fehlt", "startet nicht")

    desk.wind_up = refuse
    assert not ask(desk, "ebay.gebot_planen", artikel=ITEM, hoechstgebot=9, ende=later(600))["ok"]
    assert bidding.orders(desk.folder).all() == []


def test_an_order_can_be_changed_and_stopped_until_it_begins(desk):
    practice(desk)
    assert ask(desk, "ebay.gebot_aendern", auftrag="B1", hoechstgebot="35")["limit"] == "35,00 €"
    assert not ask(desk, "ebay.gebot_aendern", auftrag="b1")["ok"]
    assert not ask(desk, "ebay.gebot_aendern", auftrag="b1", ende=later(600))["ok"]
    assert ask(desk, "ebay.gebot_stoppen", auftrag="b1")["zustand"] == "gestoppt"
    due(desk)
    tick(desk)
    assert own_bids(desk) == []
    assert ask(desk, "ebay.gebot_stoppen", auftrag="b1")["fehler"] == "zu_spaet"


def test_one_bid_wins_at_one_step_above_the_other(desk):
    practice(desk)
    due(desk)
    tick(desk)
    tick(desk)
    assert own_bids(desk) == [3000]
    done = finish(desk)
    assert done["zustand"] == "gewonnen" and done["endpreis"] == "20,50 €"


def test_a_higher_rival_is_never_followed(desk):
    practice(desk, rival="30,50")
    due(desk)
    tick(desk)
    assert own_bids(desk) == [3000]  # allowed: the visible price was still low
    done = finish(desk)
    assert done["zustand"] == "ueberboten" and own_bids(desk) == [3000]


@pytest.mark.parametrize(
    "change, cause",
    [
        ({"angemeldet": False}, "nicht_angemeldet"),
        ({"waehrung": "USD"}, "andere_waehrung"),
        ({"versand": 999}, "versand_geaendert"),
        ({"ende": time.time() + 9000}, "ende_geaendert"),
        ({"ende": 1}, "beendet"),
        ({"startpreis": 3100}, "limit_erreicht"),
        ({"gebote": [{"wer": "ich", "limit": 500, "um": 1}]}, "schon_geboten"),
    ],
)
def test_anything_unclear_ends_without_a_bid(desk, change, cause):
    auction = practice(desk)
    auction.shelf.change("u1", **change)
    before = auction.shelf.get("u1")["gebote"]
    due(desk)
    tick(desk)
    assert auction.shelf.get("u1")["gebote"] == before
    assert bidding.orders(desk.folder).get("b1")["ursache"] == cause


def test_an_unclear_outcome_is_not_repeated(desk, monkeypatch):
    practice(desk)
    tries = []

    def broken(self, limit):
        tries.append(limit)
        raise OSError("Verbindung weg")

    monkeypatch.setattr(bidding.Practice, "bid", broken)
    due(desk)
    tick(desk)
    tick(desk)
    assert tries == [3000]
    assert ask(desk, "ebay.gebote")["auftraege"][0]["zustand"] == "unbestaetigt"


def test_a_crash_in_between_is_not_repeated(desk):
    practice(desk)
    due(desk, zustand="laeuft")
    bidding.orders(desk.folder).change("b1", faellig=time.time() - 100)
    tick(desk)
    assert own_bids(desk) == []
    assert ask(desk, "ebay.gebote")["auftraege"][0]["zustand"] == "unbestaetigt"


def test_two_timers_bid_once(desk):
    practice(desk)
    due(desk)
    timers = [Thread(target=tick, args=(desk,)) for _ in range(6)]
    for t in timers:
        t.start()
    for t in timers:
        t.join()
    assert own_bids(desk) == [3000]


def test_a_reminder_missed_while_off_is_named(desk):
    ask(desk, "ebay.gebot_planen", artikel=ITEM, hoechstgebot=9, ende=later(600))
    due(desk, ende=time.time() - 5)
    assert ask(desk, "ebay.gebote")["auftraege"][0]["zustand"] == "verpasst"
    tick(desk)
    assert desk.opened == []


def test_the_real_timer_bids_on_its_own_and_ends(tmp_path, monkeypatch):
    # Its own process, as installed; nobody asks in between.
    call = lambda card, **p: asyncio.run(service.call(card, p, home=tmp_path))  # noqa: E731
    begun = call("ebay.uebung", hoechstgebot=30, gegner=20, dauer=15, sekunden_vorher=10)
    assert begun["ok"], begun
    until = time.monotonic() + 40
    state = ""
    while state != "gewonnen" and time.monotonic() < until:
        time.sleep(0.5)
        state = bidding.orders(tmp_path).get("b1")["zustand"]
    order = bidding.orders(tmp_path).get("b1")
    assert state == "gewonnen", order
    assert 0 <= order["geboten_um"] - order["faellig"] < 5
    while (tmp_path / "ebay-zeitgeber").exists() and time.monotonic() < until:
        time.sleep(0.2)
    assert not (tmp_path / "ebay-zeitgeber").exists()


def test_the_limits_name_a_reason_and_an_alternative(desk):
    answer = ask(desk, "ebay.grenzen")
    assert answer["ok"] and answer["grund"] and answer["stattdessen"]


def test_no_code_reaches_ebay():
    for name in ("ebay.py", "bidding.py", "handover.py"):
        code = (Path(ebay.__file__).parent / name).read_text("utf-8")
        assert not any(w in code for w in ("urlopen", "httpx", "requests", "playwright", "goto("))


@pytest.mark.parametrize(
    "request_, function",
    [
        ("Öffne meine Beobachtungsliste bei eBay", "ebay.oeffnen"),
        ("Such auf eBay nach einer gebrauchten Gitarre bis 200 Euro", "ebay.suchen"),
        ("Schreib mir einen eBay-Titel für mein altes Fahrrad", "ebay.text"),
        ("Biete bei eBay kurz vor Schluss höchstens 25 Euro", "ebay.gebot"),
        ("Stopp das geplante eBay-Gebot", "ebay.gebot"),
        ("Probier das automatische eBay-Gebot an einer erfundenen Auktion aus", "ebay.uebung"),
        ("Lies mir meine neuen eBay-Nachrichten vor", "ebay.grenzen"),
        ("Kauf das für mich bei eBay", "ebay.grenzen"),
        ("What is the current price of my eBay auction?", "ebay.grenzen"),
        ("Find used headphones under 50 euros on eBay", "ebay.suchen"),
    ],
)
def test_everyday_sentences(request_, function):
    assert finding.find(request_)[0]["id"] == function


def test_the_answers_stay_short(desk):
    assert len(json.dumps(ask(desk, "karten", suche="eBay Gebot"), ensure_ascii=False)) < 7000


def test_secondary_contract_is_available_on_explicit_lookup(desk, monkeypatch):
    from kirabridge.appcards import advice

    def project(*args, **kwargs):
        return {
            "advice": {
                "contract": {"steps": [], "side_effects": []},
                "review": ["check_postcondition"],
            }
        }

    monkeypatch.setattr(advice, "project", project)
    primary, secondary = ask(desk, "karten", suche="eBay Gebot")["funktionen"][:2]
    assert "contract" in primary["advice"]
    assert secondary["advice"] == {"review": ["check_postcondition"], "contract_omitted": True}
    full = ask(desk, "karten", suche="ebay.gebote")["funktionen"]
    assert all("contract" in item["advice"] for item in full)
    assert secondary["funktion"] in {item["funktion"] for item in full}
