"""The cards for the overlay itself: its switch, and the maps of the pages."""

import asyncio
import hashlib
import json
from collections import Counter
from typing import NamedTuple

from .cards import card, take_tab
from .native import FAILURES
from .store import Refused, fold
from .surface import (
    FORMAT,
    check_layers,
    compare,
    controls,
    matches_window,
    on_screen,
    overlap,
    pairs,
    place,
    service_rows,
    state_of,
    unknown,
)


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


class _Binding(NamedTuple):
    number: int
    identity: tuple
    active: bool
    multiple: bool


async def _binding(browser, tab, page: dict) -> _Binding:
    """Chrome's tabs reply includes the window id. Tab numbers and CGWindowIDs do not."""
    if browser.page() is not tab:
        raise Refused("reiter_weg", "Der gewählte Reiter hat gewechselt.")
    if browser.where != "chrome":
        return _Binding(browser.number(tab), tuple(tab.frames), True, len(browser.pages()) > 1)
    tabs = await browser.link.ask("tabs")
    found = [row for row in tabs if row["id"] == tab.id]
    if len(found) != 1 or found[0]["url"] != page["url"]:
        raise Refused("reiter_weg", "Der Reiter zeigt nicht mehr dieselbe Seite.")
    row = found[0]
    if row.get("fenster") is None or row.get("zustand") not in ("an", "arbeitet"):
        raise Refused("reiter_weg", "Das Fenster mit der aktiven Schablone fehlt.")
    several = any(t["id"] != tab.id and t.get("zustand") in ("an", "arbeitet") for t in tabs)
    return _Binding(tab.number, (tab.id, row["fenster"], row.get("seit")), row["aktiv"], several)


async def _geometry(browser, page: dict) -> dict:
    view = await browser.geometry()
    if not view.get("nativ") or not browser.native:
        return view
    # Never attach a newly found HWND to a render area captured from a different
    # generation. Even twins with identical titles and rectangles are distinct.
    scale = view["dpr"] / (view.get("zoom") or 1)
    row = await browser.of_system(
        "find", view.get("titel") or page["titel"], view.get("fenster"), scale
    )
    if row and row.get("target") and row["target"] == view["nativ"].get("target"):
        if matches_window(view, row, view["nativ"]["fenster"]):
            return view
    return {**view, "nativ": None}


async def _read_map(desk, reiter, frame):
    browser = desk.browser
    tab = browser.page()
    if reiter not in ("", None) and str(reiter) != str(browser.number(tab)):
        raise Refused("reiter_falsch", "Die Schablone arbeitet in einem anderen Reiter.")
    page = await desk.view()
    if not desk.profile.allows(page["url"]):
        raise Refused("fremde_seite", "Die Seite gehört nicht zu diesem Profil.")
    binding = await _binding(browser, tab, page)
    view = await _geometry(browser, page)
    rows = await browser.surface()
    after_rows = await browser.surface()
    after_view = await _geometry(browser, page)
    after = await browser.look()
    if any(page.get(k) != after.get(k) for k in ("url", "geburt")):
        raise Refused("seite_geaendert", "Während des Abgleichs wurde die Seite gewechselt.")
    if binding != await _binding(browser, tab, after) or browser.page() is not tab:
        raise Refused("reiter_weg", "Die Zuordnung von Reiter und Fenster hat gewechselt.")
    if not (view["breite"] > 0 and view["hoehe"] > 0):
        raise Refused("nichts_zu_sehen", "Die Seite hat keine sichtbare Fläche.")
    live = controls(rows, view, desk.profile.meaning, desk.profile.needs_release)
    if page != after or view != after_view or rows != after_rows or page.get("bereit") is False:
        screen = unknown("Seite, Bedienelemente oder Fenster haben sich beim Abgleich geändert")
    elif view.get("titel", page["titel"]) != page["titel"]:
        screen = unknown("Fenster und Seite nennen verschiedene Titel")
    elif binding.multiple and reiter in ("", None):
        screen = unknown(
            "Mehrere Reiter sind offen. Die Nummer aus schablone.stand als reiter angeben."
        )
    elif browser.where == "chrome" and (
        not binding.active or not view.get("aktiv") or not view.get("im_vordergrund")
    ):
        screen = unknown("Der Reiter liegt nicht im Vordergrund")
    elif browser.where != "chrome" and len(tab.frames) != 1:
        screen = unknown("Die Seite enthält mehrere Rahmen mit eigenen Koordinaten")
    else:
        screen = on_screen(view, frame)
    return state_of(page["url"]), live, view, page["elemente"], screen


def _check_hits(native, target, items):
    """No input: in physical pixels the topmost window at each point must be this HWND."""
    from ctypes import wintypes

    api = native.service.api
    try:
        with api.physical_coordinates():
            for item in items:
                if point := item.get("bildschirm"):
                    hit = api.user.WindowFromPoint(wintypes.POINT(*map(round, point)))
                    if not hit or api.user.GetAncestor(hit, 2) != int(target["hwnd"]):
                        del item["bildschirm"]
                        item["sichtbar"] = False
    except FAILURES:
        for item in items:
            item.pop("bildschirm", None)


@card(
    "schablone.karte",
    "Seite erkennen, ihre Bedienkarte laden und mit dem Bildschirm abgleichen",
    fenster=(
        "windows.inspect, windows.list oder windows.window.list (ein Fenster oder "
        "vollständige Liste), alternativ {x, y, breite, hoehe}"
    ),
    suche="nur Elemente mit diesem Wort in Kennung oder Funktion",
    reiter="erwartete Nummer aus schablone.stand, ohne Reiterwechsel",
)
async def map_load(desk, fenster=None, suche="", reiter=""):
    if fenster is not None:
        try:
            service_rows(fenster)
        except ValueError:
            raise Refused(
                "angaben_falsch", "fenster braucht einen Window-Service-Rahmen."
            ) from None
    state, live, view, descriptions, screen = await _read_map(desk, reiter, fenster)
    candidates = [
        c
        for c in desk.maps.all()
        if c.get("format") == FORMAT
        and c.get("zustand") == state
        and c.get("flaeche", {}).get("art") == "website"
        and c["flaeche"].get("id") == desk.profile.host
    ]
    if not candidates:
        raise Refused(
            "karte_fehlt",
            f"Für „{state}“ gibt es noch keine Karte. schablone.erfassen nimmt sie auf.",
        )
    candidates.sort(key=lambda c: overlap(c, live), reverse=True)
    known = candidates[0]
    if len(candidates) > 1 and overlap(candidates[1], live) == overlap(known, live):
        raise Refused("karte_mehrdeutig", "Mehrere Karten passen gleich gut zur Seite.")
    result = compare(known, live, view)
    canonical = json.dumps(known, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result["surface_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
    if not result["passt"]:
        result["hinweis"] = "Die Seite sieht anders aus als die Karte. schablone.erfassen erneuert."
        screen = unknown("Die Karte stimmt nicht mit der Seite überein")
    matched = {e["id"]: k for k, e in pairs(known, live)}
    word = fold(suche)
    codes = Counter(d["kennung"] for d in descriptions)
    labels = Counter((e["art"], e["name"]) for e in live)
    details = {d["kennung"]: d for d in descriptions}
    items = []
    for entry in live:
        saved = matched.get(entry["id"], {})
        meaning = saved.get("funktion") or entry["funktion"]
        if word and word not in fold(f"{entry['id']} {meaning}"):
            continue
        detail = details.get(entry["kennung"], {})
        valid = (
            saved
            and (not saved.get("html") or saved["html"] == entry.get("html"))
            and codes[entry["kennung"]] == 1
            and not detail.get("geheim")
            and detail.get("art", entry["art"]) == entry["art"]
            and labels[entry["art"], entry["name"]] == 1
        )
        target = {
            **entry,
            "verdeckt": detail.get("verdeckt"),
            "im_bild": detail.get("im_bild"),
            "gesperrt": detail.get("gesperrt"),
            "bedienbar": detail.get("bedienbar") is True,
            "teilweise": detail.get("teilweise"),
            "grund": detail.get("grund") if "bedienbar" in detail else "treffer_ungeprueft",
        }
        item = place(target, view, screen if valid else unknown("Kein eindeutiges Bedienelement"))
        items.append({**item, "funktion": meaning})
    if word and len(items) != 1:
        screen = unknown("Die Suche ergibt kein eindeutiges Bedienelement")
        for item in items:
            item.pop("bildschirm", None)
    items = items[:120]
    if view.get("nativ") and desk.browser.native and any("bildschirm" in i for i in items):
        await asyncio.to_thread(_check_hits, desk.browser.native, view["nativ"]["target"], items)
    elif not view.get("nativ") and fenster and screen["sicher"] != "unbekannt":
        check_layers(fenster, items)
    if screen["sicher"] != "unbekannt" and not any("bildschirm" in i for i in items):
        screen = unknown("Kein eindeutig sichtbares Bedienelement")
    result["im_vordergrund"] = view.get("im_vordergrund")
    return {**result, "abgleich": screen, "elemente": items}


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
