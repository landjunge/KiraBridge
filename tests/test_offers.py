"""Real offers from a shop that lets programs read, with made-up pages instead of the network."""

import asyncio

import pytest

from kirabridge.browser import cards, finding, linked, offers

ROBOTS = "User-agent: *\nDisallow: /basket.php\n"
FAULT = (
    "<div>Dieses Angebot weist folgende Mängel auf:</div><div class='x'><hr/><b><u>{}</u></b>"
    "<br>Technisch einwandfrei.<hr/></div>"
)


def place(number, name="Phone"):
    return f"{offers.SHOP}/a.php/shop/lapstore/lang/de/a/{number}/kw/{name}/"


def row(number, title, price, features=(), variants=()):
    more = "".join(
        f'<span class="art2varianten" onclick="x"><a href="{place(n)}" >{t}</a></span>'
        for n, t in variants
    )
    return (
        f'<TR><TD class="ls-slider" onclick="location=1"><A href="{place(number)}">{title}'
        f"<ul>{''.join(f'<li>{f}</li>' for f in features)}</ul></A>{more}"
        f"<div> {price} EUR <small>inkl. USt</small></div></TD></TR>"
    )


def article(number, title, price, *, fault="", ship="4,90", grade="Gut", stock="InStock", **facts):
    facts = {"Serie": "Phone 8", "Speicherkapazität": "64 GB", "SIM-Karten Größe": "Nano"} | facts
    facts["Zustand"] = grade
    told = "".join(
        f'<div class="prop-title"> {k} </div> <div class="prop-data "> {v} </div>'
        for k, v in facts.items()
        if v
    )
    home = (
        f"Lieferung nach <b>Deutschland</b><td>bis 06.01.2027</td><td>{ship} EUR</td>"
        "<td>0,00 EUR</td>Lieferung nach <b>Belgien</b> 23,95 EUR"
        if ship
        else ""
    )
    cost = f'<span itemprop="price" content="{price}">x</span>' if price else ""
    return (
        f'<meta itemprop="sku" content="A{number}" /><meta itemprop="name" content="{title}" />'
        f'<link href="http://schema.org/{stock}" itemprop="availability" />{cost}'
        f"{FAULT.format(fault) if fault else ''}{told}{home}"
    )


HITS = [
    row(1, "Phone 8 (<b>Store</b>Deal)", "60,00", ["64 GB"]),
    row(2, "Phone 8", "ab 80,00", ["Speicher: Varianten"], [(21, "64 GB - Gut"), (22, "Neu")]),
    row(3, "Phone 12", "1.179,00"),
    row(4, "Schutzfolie für Phone 8", "9,90"),
    row(5, "Phone 8 defekt", "20,00"),
    row(6, "Phone 8 Sonderverkauf", "50,00"),
    row(7, "Radio", "10,00"),
]
WORN = "Displaymängel (Leichte Kratzer / Helligkeitsflecken etc.)"
PAGES = {
    1: article(1, "Phone 8", "60.00", fault=WORN, grade="StoreDeal mit leichten Mängeln"),
    21: article(21, "Phone 8 - Gut", "80.00"),
    22: article(22, "Phone 8 - Neu", "97.00", grade="NEU"),
    5: article(5, "Phone 8", "20.00", fault="Kamera ohne Funktion", grade="StoreDeal"),
    6: article(6, "Phone 8", ""),
}


@pytest.fixture
def web(monkeypatch):
    """The addresses that were loaded, and the pages, which a test may change."""
    pages = {f"{offers.SHOP}/robots.txt": ROBOTS}
    pages |= {place(n): p for n, p in PAGES.items()}
    pages["search"] = "<h1>Suchergebnisse</h1><div id='search-term'>x</div>" + "".join(HITS)
    asked = []

    def load(address):
        asked.append(address)
        page = pages.get("search" if "/search.php" in address else address, OSError("404"))
        if isinstance(page, Exception):
            raise page
        return address, page

    monkeypatch.setattr(offers, "load", load)
    monkeypatch.setattr(offers, "_seen", {})
    pages["asked"] = asked
    return pages


@pytest.fixture
def desk(tmp_path):
    return cards.Desk(tmp_path)


@pytest.fixture
def ask(desk, web):
    return lambda **given: asyncio.run(desk.run("angebote.suchen", {"suche": "Phone 8"} | given))


def source(answer, name="LapStore"):
    return next(s for s in answer["quellen"] if s["quelle"] == name)


def test_offers_come_with_total_price_condition_faults_and_link(ask):
    answer = ask(suche="bestes Phone 8", preis_bis="100")
    assert [(o["nummer"], o["gesamt_eur"]) for o in answer["angebote"]] == [
        ("1", 64.9),
        ("21", 84.9),
    ]
    first = answer["angebote"][0]
    assert first["maengel"] == [{"text": WORN, "art": "optisch"}]
    assert first["zustand"].startswith("StoreDeal") and first["lieferbar"] is True
    assert first["ausstattung"] == {"modell": "Phone 8", "speicher": "64 GB"}
    assert first["verkaeufer"]["art"] == "Händler" and first["link"] == place(1)
    assert "Technisch einwandfrei" in first["verkaeufer"]["sagt_zum_mangel"]
    assert "Kamerafunktion nicht einzeln bestätigt" in first["offen"]
    assert first["preisvergleich"]["unterschied_prozent"] == -24
    assert "wenige Vergleiche" in first["preisvergleich"]["aussage"]


def test_what_was_left_out_is_told_with_the_reason(ask):
    told = source(ask(preis_bis="100"))
    reasons = {e["gesamt_eur"]: e["grund"] for e in told["aussortiert"]}
    assert reasons == {
        24.9: "technischer Mangel genannt",
        101.9: "mit Versand über dem Höchstpreis",
    }
    assert told["nicht_lesbar_oder_ohne_preis"] == [place(6)]
    assert told["anderes_oder_zubehoer"] == 3 and told["gelesen"] == 4
    dearer = source(ask(suche="Phone", preis_bis="100"))["ueber_hoechstpreis"]
    assert dearer == [{"titel": "Phone 12", "ab_eur": 1179.0, "link": place(3)}]


def test_faults_can_be_refused_or_allowed(ask):
    assert [o["nummer"] for o in ask(preis_bis=100, maengel="keine")["angebote"]] == ["21"]
    everything = ask(preis_bis=100, maengel="alle", marktradar="ja")["angebote"]
    broken = next(o for o in everything if o["nummer"] == "5")
    assert broken["maengel"][0]["art"] == "technisch"
    assert broken["marktradar"]["zeile"]["defect"] == "Kamera ohne Funktion"
    assert not ask(maengel="egal")["ok"]
    assert [o["nummer"] for o in ask(preis_bis=100, ausschluss="Store")["angebote"]] == ["21"]
    # Who asks for an accessory gets it.
    assert source(ask(suche="Schutzfolie Phone"))["nicht_lesbar_oder_ohne_preis"] == [place(4)]


def test_unknown_shipping_is_open_and_never_counted_as_free(ask, web):
    web[place(1)] = article(1, "Phone 8", "60.00", ship="", grade="")
    offer = next(o for o in ask(marktradar="ja")["angebote"] if o["nummer"] == "1")
    assert offer["versand_eur"] is None and offer["gesamt_eur"] is None
    assert {"Versand nach Deutschland", "Zustand"} <= set(offer["offen"])
    assert offer["marktradar"]["fehlt"] == ["shipping", "grade"]


def test_a_row_for_marketradar_is_whole_cents_with_a_clean_link(ask):
    line = ask(preis_bis=100, marktradar="ja")["angebote"][0]["marktradar"]
    assert "fehlt" not in line
    line = line["zeile"]
    assert (line["price"], line["shipping"], line["grade"]) == (6000, 490, "b-ware")
    assert line["specs"] == {"category": "smartphone", "model": "Phone 8", "variant": "64 GB"}
    assert "?" not in line["url"] and not line["url"].endswith("/")
    assert "marktradar" not in ask(preis_bis=100)["angebote"][0]


def test_robots_are_obeyed_and_a_page_is_not_loaded_twice(ask, web):
    ask(preis_bis=100)
    before = len(web["asked"])
    ask(preis_bis=100)
    assert len(web["asked"]) == before
    offers._seen.clear()
    web[f"{offers.SHOP}/robots.txt"] = "User-agent: *\nDisallow: /search.php\n"
    web["asked"].clear()
    answer = ask()
    assert source(answer)["stand"] == "nicht unterstützt" and not answer["angebote"]
    assert web["asked"] == [f"{offers.SHOP}/robots.txt"]


@pytest.mark.parametrize(
    "page, stand",
    [(OSError("down"), "nicht erreichbar"), ("<h1>Neu gestaltet</h1>", "nicht lesbar")],
)
def test_a_failure_is_not_told_as_no_offers(ask, web, page, stand):
    web["search"] = page
    answer = ask()
    assert answer["ok"] and source(answer)["stand"] == stand
    assert "heißt nicht" in answer["hinweis"]


def test_hits_whose_form_changed_are_not_told_as_none(ask, web):
    web["search"] = f"<h1>Suchergebnisse</h1><div id='search-term'>x</div><p><a href='{place(1)}'>"
    assert source(ask())["stand"] == "nicht lesbar"
    web["search"] = "<h1>Suchergebnisse</h1><div id='search-term'>x</div>"
    offers._seen.clear()
    assert source(ask())["gefunden"] == 0


def test_other_marketplaces_are_told_and_never_loaded(ask, web):
    answer = ask()
    closed = {s["quelle"] for s in answer["quellen"] if s["stand"] == "nicht unterstützt"}
    assert closed == {c[0] for c in offers.CLOSED.values()}
    assert all(s["grund"] and s["oeffnet_sich_mit"] for s in answer["quellen"][2:])
    assert all(a.startswith(offers.SHOP) for a in web["asked"])
    web["asked"].clear()
    offers._seen.clear()
    only = ask(quellen="eBay, back market")
    assert [s["quelle"] for s in only["quellen"]] == ["eBay", "Back Market"] and not web["asked"]
    assert not ask(quellen="Flohmarkt")["ok"]
    for key in offers.CLOSED:
        assert f"{key}.suchen" in cards.CARDS


def test_finds_of_saved_searches_are_offers_with_open_details(ask, desk):
    search = desk.searches.add({"begriffe": "phone", "vergleiche": [], "treffer": []})
    ad = {"adresse": "https://www.kleinanzeigen.de/s-anzeige/x/1", "am": "2026-12-27"}
    desk.searches.change(
        search["id"],
        treffer=[
            {**ad, "nummer": "91", "titel": "Phone 8 silber", "preis": 70},
            {**ad, "nummer": "92", "titel": "Phone 8 defekt", "preis": 10},
            {**ad, "nummer": "93", "titel": "Phone 8", "preis": 300},
            {**ad, "nummer": "94", "titel": "Radio", "preis": 5},
        ],
    )
    answer = ask(preis_bis=100, quellen="kleinanzeigen")
    assert [o["nummer"] for o in answer["angebote"]] == ["91"]
    assert answer["angebote"][0]["gesamt_eur"] is None
    assert "Versand" in answer["angebote"][0]["offen"]


def test_opening_a_search_is_not_told_as_a_result(tmp_path):
    desk = cards.Desk(tmp_path)
    desk.open_link = lambda link: None
    for key in ("lapstore", "amazon"):
        answer = asyncio.run(desk.run(f"{key}.suchen", {"suche": "Phone"}))
        assert "angebote.suchen" in answer["treffer"]
    assert linked.elsewhere("youtube") == "Liest KiraBridge nicht aus."


@pytest.mark.parametrize(
    "request_",
    [
        "Finde deutschlandweit das beste iPhone bis 100 Euro inklusive Versand, leichte optische "
        "Schäden sind okay, Grundfunktionen und Kamera müssen gehen",
        "Such mir ein gebrauchtes ThinkPad unter 300 Euro",
        "Find me a used laptop under 200",
        "Such bei LapStore ein ThinkPad T14",
    ],
)
def test_a_wish_to_buy_leads_to_real_offers(request_):
    assert finding.find(request_)[0]["ablauf"][0] == "angebote.suchen"


@pytest.mark.parametrize("wish", ["", "das beste bis Euro", "x" * 121])
def test_a_wish_without_a_product_is_asked_back(ask, wish):
    assert not ask(suche=wish)["ok"]


def test_cached_offer_keeps_observation_time(ask, monkeypatch):
    first = ask(preis_bis=100, marktradar="ja")["angebote"][0]["marktradar"]["zeile"]
    original = offers.time.time
    monkeypatch.setattr(offers.time, "time", lambda: original() + 10)
    repeated = ask(preis_bis=100, marktradar="ja")["angebote"][0]["marktradar"]["zeile"]
    assert repeated["seen"] == first["seen"]
