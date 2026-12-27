"""eBay without automating eBay: links with the wanted filters, texts ready to paste, a reminder
for the end of an auction, and a practice auction for the automatic bid.

eBay's rules for automated access forbid robots, reading by machine and orders without a person
looking (ebay.de/robots.txt). So no card reads or presses anything there; what stands on the page
the person tells. These cards work without the browser service."""

import asyncio
import contextlib
import re
import time
from urllib.parse import urlencode

from . import bidding
from .bidding import cents, clock, money
from .cards import card
from .handover import copy, open_link
from .store import Refused, fold

TITLE = 80  # characters of a listing's title
MAX_LIMIT = 10_000_00
SITE = "https://www.ebay.de"
PLACES = {
    "start": ("Startseite", "/"),
    "mein": ("Mein eBay", "/mye/myebay/summary"),
    "beobachtet": ("Beobachtungsliste", "/mye/myebay/watchlist"),
    "gebote": ("Gebote und Preisvorschläge", "/mye/myebay/bidsoffers"),
    "kaeufe": ("Käufe", "/mye/myebay/purchase"),
    "verkaeufe": ("Verkäufe", "/mye/myebay/selling"),
    "gespeichert": ("Gespeicherte Suchen", "/mye/myebay/savedsearches"),
    "nachrichten": ("Nachrichten", "/mye/myebay/messages"),
    "verkaufen": ("Artikel einstellen", "/sl/sell"),
}
OTHER_WORDS = {
    "": "start",
    "startseite": "start",
    "ebay": "start",
    "mein ebay": "mein",
    "beobachtungsliste": "beobachtet",
    "beobachtete artikel": "beobachtet",
    "merkliste": "beobachtet",
    "meine gebote": "gebote",
    "kaufe": "kaeufe",
    "bestellungen": "kaeufe",
    "gekauft": "kaeufe",
    "verkaufe": "verkaeufe",
    "meine angebote": "verkaeufe",
    "angebote": "verkaeufe",
    "gespeicherte suchen": "gespeichert",
    "suchen": "gespeichert",
    "posteingang": "nachrichten",
    "artikel einstellen": "verkaufen",
    "einstellen": "verkaufen",
}
ITEM = re.compile(
    r"https://(?:www\.|m\.)?ebay\.(?:de|at|ch|com|co\.uk|fr|it|es)/itm/(?:[^/?#\s]+/)?(\d{9,14})"
    r"(?:[/?#]\S*)?"
)
KINDS = {"": {}, "auktion": {"LH_Auction": 1}, "sofortkauf": {"LH_BIN": 1}}
STATES = {"": {}, "neu": {"LH_ItemCondition": 1000}, "gebraucht": {"LH_ItemCondition": 3000}}
ORDERS = {"": {}, "endet": {"_sop": 1}, "preis": {"_sop": 15}, "neueste": {"_sop": 10}}


def item_number(value) -> str:
    text = str(value).strip()
    if hit := ITEM.fullmatch(text):
        return hit[1]
    number = re.sub(r"\s", "", text)
    if re.fullmatch(r"\d{9,14}", number):
        return number
    raise Refused(
        "artikel_unklar",
        "Gebraucht wird die eBay-Artikelnummer (9 bis 14 Ziffern) oder der Link des Artikels.",
    )


def choice(table: dict, value, name: str) -> dict:
    word = fold(value)
    if word in table:
        return table[word]
    raise Refused("angaben_falsch", f"{name}: {', '.join(k for k in table if k)} oder leer.")


def moment(text) -> float:
    """The end of an auction as the person reads it, in the time of this computer."""
    text = " ".join(str(text).split())
    text = re.sub(r"\s*(Uhr|MEZ|MESZ)$", "", text, flags=re.IGNORECASE)
    for form in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%d.%m.%Y %H:%M"):
        for seconds in (":%S", ""):
            with contextlib.suppress(ValueError, OverflowError):
                parts = time.strptime(text, form + seconds)
                return time.mktime((*parts[:8], -1))
    raise Refused(
        "zeit_unklar",
        "Das Auktionsende mit Datum und Uhrzeit angeben, z. B. 2026-12-31 20:15:30. "
        "Es steht auf der Artikelseite.",
    )


def number(value, name: str, least: int, most: int) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError):
        result = least - 1
    if not least <= result <= most:
        raise Refused("angaben_falsch", f"{name}: ganze Zahl von {least} bis {most}.")
    return result


def limit_of(value) -> int:
    limit = cents(value, "Das Höchstgebot")
    if not 100 <= limit <= MAX_LIMIT:
        raise Refused("betrag_unklar", f"Das Höchstgebot liegt zwischen 1 € und {money(MAX_LIMIT)}")
    return limit


def shown(order: dict) -> dict:
    """An order as the person must see it: article, money and moment without a calculation."""
    state, reason = order["zustand"], order.get("grund", "")
    if state == "geplant" and time.time() > order["ende"]:
        state, reason = "verpasst", "Der Rechner war zum Zeitpunkt aus."
    elif state == "laeuft" and time.time() > order["faellig"] + 60:
        state, reason = "unbestaetigt", "Mittendrin abgebrochen. Nicht wiederholen, nachsehen."
    real = order["art"] == "erinnerung"
    return {
        "auftrag": order["id"],
        "art": "Erinnerung, der Mensch bietet selbst" if real else "Übungsauktion, nur hier",
        "artikel": order["artikel"],
        "name": order["name"],
        "waehrung": order["waehrung"],
        "limit": money(order["limit"]),
        "versand": "unbekannt" if order["versand"] is None else money(order["versand"]),
        **(
            {"hoechstens_gesamt": money(order["limit"] + order["versand"])}
            if order["versand"] is not None
            else {}
        ),
        "auktionsende": clock(order["ende"]),
        ("erinnerung_um" if real else "gebot_um"): clock(order["faellig"]),
        "zustand": state,
        **({"grund": reason} if reason else {}),
        **({"endpreis": money(order["endpreis"])} if "endpreis" in order else {}),
        **({"link": order["link"]} if real else {}),
    }


@card(
    "ebay.oeffnen",
    "eBay im Chrome des Menschen öffnen: Bereich oder Artikel",
    "bedienen",
    ort="start, mein, beobachtet, gebote, kaeufe, verkaeufe, gespeichert, nachrichten, verkaufen, "
    "Artikelnummer oder Artikellink; leer = Startseite",
)
async def ebay_open(desk, ort=""):
    word = fold(ort)
    word = OTHER_WORDS.get(word, word)
    if word in PLACES:
        name, path = PLACES[word]
        link = SITE + path
    elif re.search(r"\d{9}|https?:", str(ort)):
        key = item_number(ort)
        name, link = f"Artikel {key}", f"{SITE}/itm/{key}"
    else:
        raise Refused(
            "ort_unbekannt",
            "Diesen Bereich gibt es hier nicht. Für Waren ebay.suchen benutzen.",
            bereiche=list(PLACES),
        )
    await asyncio.to_thread(desk.open_link or open_link, link)
    return {
        "geoeffnet": name,
        "link": link,
        "hinweis": "Der Link ist an Chrome übergeben. Was eBay dort zeigt, sieht nur der Mensch.",
    }


@card(
    "ebay.suchen",
    "eBay-Suche mit Filtern öffnen; die Treffer liest der Mensch",
    "bedienen",
    suche="*was gesucht wird, z. B. Lego Technic 8880",
    preis_bis="höchster Preis in Euro",
    preis_ab="niedrigster Preis in Euro",
    art="auktion oder sofortkauf; leer = beides",
    zustand="neu oder gebraucht; leer = alles",
    sortierung="endet (bald endende zuerst), preis (mit Versand, günstigste zuerst) oder neueste",
)
async def ebay_search(desk, suche, preis_bis="", preis_ab="", art="", zustand="", sortierung=""):
    words = " ".join(str(suche).split())
    if not 1 <= len(words) <= 300:
        raise Refused("angaben_falsch", "Der Suchtext hat 1 bis 300 Zeichen.")
    filters = {"_nkw": words}
    amounts = {}
    for key, value, name in (("_udlo", preis_ab, "preis_ab"), ("_udhi", preis_bis, "preis_bis")):
        if str(value).strip():
            amounts[key] = cents(value, name)
            filters[key] = f"{amounts[key] // 100}.{amounts[key] % 100:02d}"
    if len(amounts) == 2 and amounts["_udlo"] > amounts["_udhi"]:
        raise Refused("angaben_falsch", "preis_ab liegt über preis_bis.")
    filters |= choice(KINDS, art, "art") | choice(STATES, zustand, "zustand")
    filters |= choice(ORDERS, sortierung, "sortierung")
    link = f"{SITE}/sch/i.html?{urlencode(filters)}"
    await asyncio.to_thread(desk.open_link or open_link, link)
    return {
        "gesucht": words,
        "link": link,
        "hinweis": "Die Suche ist in Chrome geöffnet. Treffer und Preise liest KiraBridge nicht "
        "aus; der Mensch nennt Artikelnummer oder kopiert, was er vergleichen will. Lesbare "
        "Marktplätze durchsucht angebote.suchen.",
    }


@card(
    "ebay.text",
    "Text für eBay prüfen und zum Einfügen bereitlegen; nichts wird eingestellt oder gesendet",
    "bedienen",
    text="*fertiger Text",
    art="titel (höchstens 80 Zeichen), beschreibung oder nachricht; leer = beschreibung",
)
async def ebay_text(desk, text, art=""):
    kind = fold(art) or "beschreibung"
    if kind not in ("titel", "beschreibung", "nachricht"):
        raise Refused("angaben_falsch", "art: titel, beschreibung oder nachricht.")
    text = " ".join(str(text).split()) if kind == "titel" else str(text).strip()
    if not text:
        raise Refused("angaben_falsch", "Der Text ist leer.")
    if kind == "titel" and len(text) > TITLE:
        raise Refused(
            "zu_lang", f"Der Titel hat {len(text)} Zeichen, {TITLE} sind erlaubt.", titel=text
        )
    copied = await asyncio.to_thread(desk.copy or copy, text)
    return {
        "eingestellt": False,
        "art": kind,
        "text": text,
        "zeichen": len(text),
        "in_zwischenablage": copied,
        "hinweis": (
            "Der Text liegt in der Zwischenablage, der vorige Inhalt ist ersetzt. "
            if copied
            else "Die Zwischenablage war nicht erreichbar; den Text aus 'text' übernehmen. "
        )
        + "Einfügen, Prüfen und Absenden macht der Mensch auf eBay.",
    }


@card(
    "ebay.gebot_planen",
    "Vor dem Ende einer Auktion erinnern, mit Artikel und Limit bereit; bieten macht der Mensch",
    "schreiben",
    artikel="*Artikelnummer oder Artikellink",
    hoechstgebot="*Limit des Menschen in Euro ohne Versand, z. B. 25,50; nie selbst festlegen",
    ende="*Auktionsende laut Artikelseite, z. B. 2026-12-31 20:15:30",
    versand="Versandkosten in Euro laut Artikelseite, 0 = kostenlos",
    sekunden_vorher="wie lange vor dem Ende, 20 bis 3600; leer = 90",
    name="kurze Bezeichnung des Artikels",
)
async def ebay_plan(desk, artikel, hoechstgebot, ende, versand="", sekunden_vorher=90, name=""):
    key, limit, end = item_number(artikel), limit_of(hoechstgebot), moment(ende)
    before = number(sekunden_vorher or 90, "sekunden_vorher", 20, 3600)
    shipping = cents(versand, "Der Versand") if str(versand).strip() else None
    left = end - time.time()
    if left < before + 5:
        raise Refused("zu_spaet", f"Bis zum Ende sind es nur noch {max(0, round(left))} s.")
    if left > 31 * 86400:
        raise Refused("zeit_unklar", "Das Auktionsende liegt über einen Monat entfernt.")
    label = " ".join(str(name).split())[:80] or f"Artikel {key}"
    with bidding.locked(desk.folder):
        shelf = bidding.orders(desk.folder)
        for old in shelf.all():
            if old["artikel"] == key and old["zustand"] in bidding.OPEN and old["ende"] > end - 60:
                raise Refused(
                    "schon_geplant",
                    f"Für den Artikel gibt es schon {old['id']}. ebay.gebot_aendern benutzen.",
                    auftrag=shown(old),
                )
        order = shelf.add(
            {
                "art": "erinnerung",
                "artikel": key,
                "name": label,
                "link": f"{SITE}/itm/{key}",
                "waehrung": "EUR",
                "limit": limit,
                "versand": shipping,
                "ende": end,
                "vorher": before,
                "faellig": end - before,
                "zustand": "geplant",
            }
        )
    await start_timer(desk, order)
    return {
        **shown(order),
        "hinweis": "Erinnerung geplant, kein Gebot abgegeben. Zum Zeitpunkt öffnet sich der "
        "Artikel in Chrome, das Limit liegt in der Zwischenablage und eine Mitteilung erscheint. "
        "Der Rechner muss dann an und wach sein. Der Zeitpunkt ist nicht garantiert. Wer sicher "
        "gehen will, gibt das Limit schon vorher auf eBay ein; eBay bietet nur so hoch wie nötig.",
    }


async def start_timer(desk, order: dict) -> None:
    try:
        await asyncio.to_thread(desk.wind_up or bidding.wind_up, desk.folder)
    except (Refused, OSError):
        with bidding.locked(desk.folder):
            bidding.orders(desk.folder).remove(order["id"])
        raise


def changeable(shelf, key: str) -> dict:
    order = shelf.get(fold(key))
    if order["zustand"] != "geplant" or order["faellig"] <= time.time():
        raise Refused(
            "zu_spaet", "Der Auftrag läuft schon oder ist erledigt.", auftrag=shown(order)
        )
    return order


@card(
    "ebay.gebot_aendern",
    "Geplanten Auktionsauftrag ändern: Limit, Ende, Vorlauf oder Versand",
    "schreiben",
    auftrag="*Kennung aus ebay.gebote, z. B. b1",
    hoechstgebot="neues Limit in Euro",
    ende="neues Auktionsende",
    versand="neue Versandkosten in Euro",
    sekunden_vorher="neuer Vorlauf, 20 bis 3600",
)
async def ebay_change(desk, auftrag, hoechstgebot="", ende="", versand="", sekunden_vorher=""):
    with bidding.locked(desk.folder):
        shelf = bidding.orders(desk.folder)
        order = changeable(shelf, auftrag)
        if order["art"] == "uebung" and (str(ende).strip() or str(versand).strip()):
            raise Refused("angaben_falsch", "In der Übung stehen Ende und Versand fest.")
        new = {}
        if str(hoechstgebot).strip():
            new["limit"] = limit_of(hoechstgebot)
        if str(versand).strip():
            new["versand"] = cents(versand, "Der Versand")
        if str(ende).strip():
            new["ende"] = moment(ende)
        if str(sekunden_vorher).strip():
            least = 20 if order["art"] == "erinnerung" else 2
            new["vorher"] = number(sekunden_vorher, "sekunden_vorher", least, 3600)
        if not new:
            raise Refused("angaben_falsch", "Es fehlt, was sich ändern soll.")
        new["faellig"] = new.get("ende", order["ende"]) - new.get("vorher", order["vorher"])
        if new["faellig"] < time.time() + 2:
            raise Refused("zu_spaet", "Der neue Zeitpunkt wäre schon vorbei. Nichts geändert.")
        order = shelf.change(order["id"], **new)
    await asyncio.to_thread(desk.wind_up or bidding.wind_up, desk.folder)
    return shown(order)


@card(
    "ebay.gebot_stoppen",
    "Geplanten Auktionsauftrag stoppen",
    "schreiben",
    auftrag="*Kennung aus ebay.gebote, z. B. b1",
)
async def ebay_stop(desk, auftrag):
    with bidding.locked(desk.folder):
        shelf = bidding.orders(desk.folder)
        order = shelf.change(changeable(shelf, auftrag)["id"], zustand="gestoppt")
    return shown(order)


@card("ebay.gebote", "Auktionsaufträge mit Limit, Zeitpunkt und Ergebnis")
async def ebay_orders(desk):
    kept = [shown(o) for o in bidding.orders(desk.folder).all()][-20:]
    if any(o["zustand"] in ("geplant", "geboten") for o in kept):
        await asyncio.to_thread(desk.wind_up or bidding.wind_up, desk.folder)
    return {
        "auftraege": kept[::-1],
        "hinweis": "Ob ein Gebot auf eBay den Zuschlag bekam, steht nur dort: "
        "ebay.oeffnen mit ort 'gebote'."
        if kept
        else "Kein Auftrag. ebay.gebot_planen legt eine Erinnerung an, ebay.uebung probiert das "
        "automatische Gebot.",
    }


@card(
    "ebay.uebung",
    "Automatisches Gebot in letzter Sekunde an einer erfundenen Auktion üben, ohne eBay und Geld",
    "schreiben",
    hoechstgebot="*Limit in Euro, z. B. 25,50",
    gegner="Höchstgebot eines erfundenen Mitbietenden in Euro; leer = vier Fünftel des Limits",
    dauer="Sekunden bis zum Ende, 15 bis 600; leer = 60",
    sekunden_vorher="wie lange vor dem Ende geboten wird, 2 bis 60; leer = 10",
)
async def ebay_practice(desk, hoechstgebot, gegner="", dauer=60, sekunden_vorher=10):
    limit = limit_of(hoechstgebot)
    rival = cents(gegner, "gegner") if str(gegner).strip() else limit * 4 // 5
    lasting = number(dauer or 60, "dauer", 15, 600)
    before = number(sekunden_vorher or 10, "sekunden_vorher", 2, 60)
    if before > lasting - 5:
        raise Refused("angaben_falsch", "Der Vorlauf ist länger als die Auktion.")
    auction = await asyncio.to_thread(
        lambda: bidding.Practice.start(
            desk.folder, seconds=lasting, price=100, shipping=499, rival=rival
        )
    )
    with bidding.locked(desk.folder):
        order = bidding.orders(desk.folder).add(
            {
                "art": "uebung",
                "artikel": auction["id"],
                "name": "Übungsartikel",
                "waehrung": "EUR",
                "limit": limit,
                "versand": auction["versand"],
                "ende": auction["ende"],
                "vorher": before,
                "faellig": auction["ende"] - before,
                "zustand": "geplant",
            }
        )
    await start_timer(desk, order)
    return {
        **shown(order),
        "hinweis": f"Erfundene Auktion, kein echtes Gebot. In {lasting + 2} s steht das Ergebnis "
        "in ebay.gebote. Bis dahin mit ebay.gebot_aendern oder ebay.gebot_stoppen änderbar.",
    }


@card("ebay.grenzen", "Was bei eBay nicht geht und warum: auslesen, bieten, kaufen, einstellen")
async def ebay_limits(desk):
    return {
        "nicht_moeglich": [
            "Treffer, Preise, Nachrichten oder Bestellungen auf eBay auslesen",
            "auf eBay bieten, kaufen, bezahlen, einstellen, ändern oder Nachrichten senden",
            "Bedien-Schablone über eBay legen",
        ],
        "grund": "eBay untersagt automatischen Zugriff ohne ausdrückliche Genehmigung, dazu "
        "KI-gesteuerte Bots und Bestellungen ohne Prüfung durch einen Menschen. Sniper-Software "
        "erlaubt die eBay-Hilfe zwar; ob das auch für einen KI-Assistenten gilt, ist offen.",
        "quellen": [
            "https://www.ebay.de/robots.txt",
            "https://www.ebay.de/help/buying/bidding/gebote-der-letzten-sekunde-platzieren?id=4224",
        ],
        "stattdessen": "Suche mit Filtern oder Bereich öffnen, Texte bereitlegen, rechtzeitig an "
        "eine Auktion erinnern, das automatische Gebot an einer erfundenen Auktion üben. Was der "
        "Mensch aus eBay in den Chat kopiert, lässt sich vergleichen und beantworten.",
    }
