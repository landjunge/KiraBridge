"""Quoka by links and ready texts, without reading or pressing anything there.

Quoka's terms name no bots, but its server turns programs away (403) and its robots.txt keeps the
person's own area closed to them. So what stands on the page the person tells. The addresses are
those Quoka's help and search results link to. These cards work without the browser service."""

import asyncio
import re
from urllib.parse import urlencode

from .cards import card
from .handover import copy, open_link
from .store import Refused, fold

SITE = "https://www.quoka.de"
HELP = "https://hilfebereich.quoka.de"
PLACES = {
    "start": ("Startseite", f"{SITE}/"),
    "anzeigen": ("Meine Anzeigen", f"{SITE}/my-articles"),
    "nachrichten": ("Nachrichten", f"{SITE}/messages"),
    "profil": ("Kontaktdaten", f"{SITE}/profile-edit"),
    "kontakt": ("Kontakt zu Quoka", f"{SITE}/contact"),
    "hilfe": ("Hilfebereich", f"{HELP}/"),
    "richtlinien": ("Richtlinien für Anzeigen", f"{HELP}/richtlinien-fur-anzeigen-auf-quoka/"),
    "preise": ("Preise und Zahlungen", f"{HELP}/preise-und-zahlungen/"),
    "sicherheit": ("Sicherheitstipps", f"{HELP}/sicherheitstipps/"),
}
OTHER_WORDS = {
    "": "start",
    "startseite": "start",
    "quoka": "start",
    "inserieren": "start",
    "anzeige aufgeben": "start",
    "meine anzeigen": "anzeigen",
    "mein quoka": "anzeigen",
    "posteingang": "nachrichten",
    "postfach": "nachrichten",
    "kontaktdaten": "profil",
    "support": "kontakt",
    "regeln": "richtlinien",
    "kosten": "preise",
    "sicherheitstipps": "sicherheit",
}
AD = re.compile(
    r"https://(?:www\.)?quoka\.de(/anzeigen/[\w/-]+/anzeige/[\w-]+/\w+\.html)(?:[?#]\S*)?"
)
SECTIONS = {
    "": "",
    "alles moegliche": "alles-moegliche",
    "auto": "auto-motorrad",
    "bekanntschaften": "bekanntschaften",
    "hobby": "hobby-freizeit",
    "immobilien": "immobilienmarkt",
    "jobs": "jobs-business",
    "musik": "hobby-freizeit/musik-equipment",
    "sport": "sport-wellness",
    "tiere": "tiermarkt",
}
STATES = (
    "baden-wuerttemberg bayern berlin brandenburg bremen hamburg hessen mecklenburg-vorpommern "
    "niedersachsen nordrhein-westfalen rheinland-pfalz saarland sachsen sachsen-anhalt "
    "schleswig-holstein thueringen"
).split()
NOT_IN_TEXT = (
    (
        "Link oder Webseite",
        r"https?:|www\.|\b[\w-]{2,}\.(?:de|com|net|org|eu|info|shop|at|ch)\b",
    ),
    ("E-Mail-Adresse", r"\S+@\S+\.\w{2,}"),
    ("Telefonnummer", r"(?<![\d.,])(?:\+|0)\d(?:[ /()-]*\d){6,}"),
    ("Messenger-Kontakt", r"\b(?:whats ?app|telegram|instagram|snapchat)\b|(?<!\S)@\w{3,}"),
)


def in_link(text: str) -> str:
    """A name as Quoka writes it in its addresses: München is muenchen."""
    text = str(text).strip().lower()
    for letter, plain in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(letter, plain)
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")


async def hand_over(desk, name: str, link: str) -> dict:
    await asyncio.to_thread(desk.open_link or open_link, link)
    return {
        "geoeffnet": name,
        "link": link,
        "hinweis": "Der Link ist an Chrome übergeben. Was Quoka dort zeigt, sieht nur der Mensch.",
    }


@card(
    "quoka.oeffnen",
    "Quoka im Chrome des Menschen öffnen: Bereich oder Anzeige",
    "bedienen",
    ort="start, anzeigen, nachrichten, profil, kontakt, hilfe, richtlinien, preise, sicherheit "
    "oder der Link einer Anzeige; leer = Startseite",
)
async def quoka_open(desk, ort=""):
    word = fold(ort)
    word = OTHER_WORDS.get(word, word)
    if word in PLACES:
        return await hand_over(desk, *PLACES[word])
    if hit := AD.fullmatch(str(ort).strip()):
        return await hand_over(desk, "Anzeige", SITE + hit[1])
    raise Refused(
        "ort_unbekannt",
        "Diesen Bereich gibt es hier nicht. Für Waren quoka.suchen benutzen.",
        bereiche=list(PLACES),
    )


@card(
    "quoka.suchen",
    "Quoka-Suche öffnen, mit Rubrik und Ort; die Treffer liest der Mensch",
    "bedienen",
    suche="was gesucht wird, z. B. E-Gitarre; leer nur mit rubrik, stadt oder verschenken",
    rubrik=", ".join(k for k in SECTIONS if k) + "; leer = alle",
    stadt="Stadt, nur zusammen mit bundesland",
    bundesland="Bundesland der Stadt, z. B. Bayern",
    verschenken="ja = nur Sachen zu verschenken",
)
async def quoka_search(desk, suche="", rubrik="", stadt="", bundesland="", verschenken=""):
    wanted = " ".join(str(suche).split())
    if len(wanted) > 100:
        raise Refused("angaben_falsch", "Der Suchtext hat höchstens 100 Zeichen.")
    section = SECTIONS.get(fold(in_link(rubrik).replace("-", " ")))
    if section is None:
        raise Refused(
            "angaben_falsch",
            "Diese Rubrik kennt die Karte nicht. Ohne rubrik suchen; der Mensch wählt sie dort.",
            rubriken=[k for k in SECTIONS if k],
        )
    town, state = in_link(stadt), in_link(bundesland)
    if bool(town) != bool(state) or (state and state not in STATES):
        raise Refused(
            "angaben_falsch",
            "stadt und bundesland gehören zusammen, z. B. Köln und Nordrhein-Westfalen.",
        )
    free = fold(verschenken)
    if free not in ("", "ja", "nein", "true", "false"):
        raise Refused("angaben_falsch", "verschenken: ja oder leer.")
    filters = {"q": wanted} if wanted else {}
    if free in ("ja", "true"):
        filters["pricetype"] = "zu verschenken"
    path = "".join(f"{part}/" for part in ("anzeigen", section, state, town) if part)
    if path == "anzeigen/" and not filters:
        raise Refused("angaben_falsch", "Es fehlt, was gesucht wird.")
    link = f"{SITE}/{path}" + (f"?{urlencode(filters)}" if filters else "")
    return {
        **await hand_over(desk, "Suche", link),
        "gesucht": wanted,
        "hinweis": "Die Suche ist in Chrome geöffnet. Treffer liest KiraBridge nicht aus. Preis "
        "und Umkreis stellt der Mensch auf der Seite ein.",
    }


@card(
    "quoka.text",
    "Text für Quoka prüfen und zum Einfügen bereitlegen; nichts wird veröffentlicht oder gesendet",
    "bedienen",
    text="*fertiger Text",
    art="titel, beschreibung oder nachricht; leer = beschreibung",
)
async def quoka_text(desk, text, art=""):
    kind = fold(art) or "beschreibung"
    if kind not in ("titel", "beschreibung", "nachricht"):
        raise Refused("angaben_falsch", "art: titel, beschreibung oder nachricht.")
    text = " ".join(str(text).split()) if kind == "titel" else str(text).strip()
    if not text:
        raise Refused("angaben_falsch", "Der Text ist leer.")
    noticed = []
    if kind != "nachricht":
        noticed = [
            f"{name} im Anzeigentext erlaubt Quoka nur, wo das Gesetz ein Impressum verlangt."
            for name, form in NOT_IN_TEXT
            if re.search(form, text, re.IGNORECASE)
        ]
        if kind == "beschreibung" and len(text.split()) < 2:
            noticed.append("Quoka verlangt mindestens zwei Wörter.")
    copied = await asyncio.to_thread(desk.copy or copy, text)
    return {
        "veroeffentlicht": False,
        "art": kind,
        "text": text,
        "zeichen": len(text),
        "beanstandet": noticed,
        "in_zwischenablage": copied,
        "hinweis": (
            "Der Text liegt in der Zwischenablage, der vorige Inhalt ist ersetzt. "
            if copied
            else "Die Zwischenablage war nicht erreichbar; den Text aus 'text' übernehmen. "
        )
        + "Einfügen, Prüfen und Absenden macht der Mensch auf Quoka."
        + (" Vorher sagen, was beanstandet ist." if noticed else ""),
    }


@card(
    "quoka.grenzen",
    "Was bei Quoka nicht geht, was Geld kostet und welche Regeln für Anzeigen gelten",
)
async def quoka_limits(desk):
    return {
        "nicht_moeglich": [
            "Treffer, eigene Anzeigen oder Nachrichten auf Quoka auslesen",
            "Anzeigen veröffentlichen, ändern, erneuern, deaktivieren oder löschen",
            "Nachrichten senden, anmelden, bezahlen, Premium, QREDITS oder VIP kaufen",
        ],
        "grund": "Quoka weist Programme ab und sperrt den eigenen Bereich laut robots.txt für sie. "
        "Eine Regel zu KI-Assistenten steht nicht in den AGB; das ist offen.",
        "regeln": [
            "Eine Anzeige nur einmal und nur in einer Rubrik; nur ein Konto je Zweck.",
            "Keine Links und Kontaktdaten im Anzeigentext, keine QR-Codes oder Fremdlogos.",
            "Eine Anzeige läuft 90 Tage. Unter Meine Anzeigen ist Erneuern einmal am Tag "
            "kostenlos, für höchstens fünf Anzeigen; Bekanntschaften ausgenommen.",
            "Verkauft: Anzeige deaktivieren. Endgültig löschen geht erst danach.",
            "Nachrichten löscht Quoka nach 30 Tagen.",
        ],
        "kostet": "Inserieren ist in den meisten Rubriken kostenlos. Geld kosten Premium, "
        "AUTO-PUSH, Exklusiv-Anzeigen, VIP (verlängert sich von selbst), QREDITS und "
        "Bekanntschaften ab der elften Anzeige. Im letzten Schritt nichts davon wählen.",
        "stand": "27.12.2026",
        "quellen": [
            f"{HELP}/agb/",
            f"{HELP}/richtlinien-fur-anzeigen-auf-quoka/",
            f"{HELP}/anzeigen-erstellen-und-verwalten/",
            f"{HELP}/preise-und-zahlungen/",
            f"{SITE}/robots.txt",
        ],
        "stattdessen": "Bereich oder Suche öffnen, Anzeigentext prüfen und bereitlegen. Was der "
        "Mensch aus Quoka in den Chat kopiert, lässt sich vergleichen und beantworten.",
    }
