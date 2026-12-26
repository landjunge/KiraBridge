"""The cards for the overlay itself: its switch, and the maps of the pages."""

import asyncio

from .cards import card, take_tab
from .store import Refused, fold
from .surface import compare, controls, on_screen, place, state_of


async def seen(desk) -> tuple[str, list[dict], dict]:
    page = await desk.view()
    view = await desk.browser.geometry()
    live = controls(
        await desk.browser.surface(), view, desk.profile.meaning, desk.profile.needs_release
    )
    return state_of(page["url"]), live, view


@card("schablone.stand", "Ist die Schablone in Chrome an, in welchem Tab, was ist möglich")
async def overlay_state(desk):
    if desk.browser.where != "chrome":
        return {"browser": "eigen", "schablone": "an" if desk.browser.show else "ausgeblendet"}
    tabs = [
        {
            "tab": t.number,
            "seite": t.name,
            "schablone": t.state,
            "gemeint": t is desk.browser.active,
            "vorn": t.front,
        }
        for t in desk.browser.pages()
    ]
    meant = desk.browser.active
    ready = bool(meant and not meant.gone and meant.state in ("an", "arbeitet"))
    if not ready and desk.browser.others():
        return {
            "browser": "chrome",
            "bedienbar": False,
            "tabs": tabs,
            "hinweis": "Der bisherige Tab ist zu, aus oder pausiert. browser.reiter wählt einen "
            "der eingeschalteten.",
        }
    return {
        "browser": "chrome",
        "bedienbar": ready,
        "tabs": tabs,
        "hinweis": ""
        if ready
        else "Einschalten: in Chrome über das Symbol der Erweiterung oder Alt+Umschalt+K; "
        "wünscht es der Mensch per Sprache: schablone.schalten an=true."
        if tabs
        else "Keine unterstützte Seite offen. browser.oeffnen öffnet sie.",
    }


@card(
    "schablone.schalten",
    "Schablone im Chrome-Tab ein- oder ausschalten, nur auf Wunsch des Menschen",
    "bedienen",
    an="*true oder false",
    reiter="Nummer aus schablone.stand; sonst der Tab, in dem gerade gearbeitet wird",
)
async def overlay_switch(desk, an, reiter=""):
    if desk.browser.where != "chrome":
        raise Refused("nur_chrome", "Im eigenen Browser: browser.schablone.")
    if reiter not in ("", None):
        take_tab(desk, reiter)
    await desk.browser.switch(fold(an) not in ("false", "nein", "aus", "0"))
    return {"seite": desk.browser.page().name, "schablone": desk.browser.page().state}


@card("schablone.erfassen", "Bedienkarte dieser Seite aufnehmen oder erneuern", "schreiben")
async def map_learn(desk):
    state, live, view = await seen(desk)
    for _ in range(8):  # parts of a page come late: until twice the same is there
        before = {e["id"] for e in live}
        await asyncio.sleep(0.7)
        state, live, view = await seen(desk)
        if live and before == {e["id"] for e in live}:
            break
    if not live:
        raise Refused("nichts_zu_sehen", "Auf dieser Seite sind keine Bedienelemente zu sehen.")
    known, outcome = desk.maps.learn(state, live, view)
    unnamed = [e["id"] for e in known["elemente"] if not e["funktion"]]
    return {
        "karte_der_seite": known["id"],
        "version": known["version"],
        "ergebnis": outcome,
        "elemente": len(known["elemente"]),
        "ohne_funktion": unnamed[:40],
        "hinweis": "Gespeichert sind Namen und Lage, keine Inhalte. schablone.benennen ergänzt.",
    }


@card(
    "schablone.karte",
    "Seite erkennen, ihre Bedienkarte laden und mit dem Bildschirm abgleichen",
    fenster="Rahmen vom Window-Service: {x, y, breite, hoehe}",
    suche="nur Elemente mit diesem Wort in Kennung oder Funktion",
)
async def map_load(desk, fenster=None, suche=""):
    if fenster is not None and not (
        isinstance(fenster, dict)
        and all(isinstance(fenster.get(k), int | float) for k in ("x", "y", "breite", "hoehe"))
    ):
        raise Refused("angaben_falsch", "fenster braucht x, y, breite, hoehe als Zahlen.")
    state, live, view = await seen(desk)
    known = desk.maps.best(state, live)
    if not known:
        raise Refused(
            "karte_fehlt",
            f"Für „{state}“ gibt es noch keine Karte. schablone.erfassen nimmt sie auf.",
        )
    result = compare(known, live, view)
    screen = on_screen(view, fenster)
    meanings = {}
    for entry in known["elemente"]:
        meanings[entry["id"]] = entry["funktion"]
    word = fold(suche)
    items = [
        {**place(e, view, screen), "funktion": meanings.get(e["id"]) or e["funktion"]}
        for e in live
        if not word or word in fold(f"{e['id']} {meanings.get(e['id']) or e['funktion']}")
    ]
    if not result["passt"]:
        result["hinweis"] = "Die Seite sieht anders aus als die Karte. schablone.erfassen erneuert."
    result["im_vordergrund"] = view.get("im_vordergrund")
    return {**result, "abgleich": screen, "elemente": items[:120]}


@card(
    "schablone.benennen",
    "Einem Element der Bedienkarte seine Funktion geben",
    "schreiben",
    karte="*z. B. p-anzeige-aufgeben",
    element="*z. B. feld.titel",
    funktion="*wofür es da ist",
)
async def map_name(desk, karte, element, funktion):
    entry = desk.maps.name_control(karte, element, str(funktion).strip()[:200])
    return {"element": entry["id"], "funktion": entry["funktion"]}


@card(
    "schablone.karten",
    "Alle gespeicherten Bedienkarten",
    karte="eine davon vollständig, z. B. p-anzeige-aufgeben",
)
async def map_list(desk, karte=""):
    if karte:
        return {"bedienkarten": [desk.maps.get(str(karte))]}
    return {
        "bedienkarten": [
            {
                "karte": c["id"],
                "version": c["version"],
                "elemente": len(c["elemente"]),
                "erfasst": c["erfasst"],
            }
            for c in desk.maps.all()
        ]
    }
