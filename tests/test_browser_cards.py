"""The browser cards as a caller uses them: only card names and values, a real Chromium, and a
made-up site. What reached the site is read from the site itself, not from the answers."""

import asyncio
import struct
import sys
import zlib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from classifieds_site import Site

from kirabridge.browser import cards, drafts
from kirabridge.browser.kleinanzeigen import Kleinanzeigen
from kirabridge.browser.store import Refused

AD = {
    "titel": "Plattenspieler Dual 1229 mit Haube",
    "beschreibung": "Läuft ruhig, neue Nadel.\nKleiner Kratzer an der Haube, siehe Foto 2. "
    "Maße 42 x 36 cm, Baujahr 1973.",
    "kategorie": "Elektronik > Audio & Hifi",
    "zustand": "Gut",
    "preis": "1.250 €",
    "preisart": "VB",
    "plz": "50667",
    "ort": "Köln Deutz",
    "versand": "Nur Abholung",
}


def chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            return Path(p.chromium.executable_path).exists()
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not chromium(), reason="Chromium for Playwright is missing")


def png(path: Path, color: tuple, comment: bytes = b"GPS 50.94 6.96") -> str:
    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\0" + bytes(color) * 40 for _ in range(30))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 40, 30, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", b"Comment\0" + comment)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    return str(path)


@pytest.fixture
def site():
    site = Site()
    yield site
    site.close()


@pytest.fixture
async def desk(tmp_path, site):
    told = []
    desk = cards.Desk(
        tmp_path / "data",
        profile=Kleinanzeigen(site.base),
        headless=True,
        notify=lambda *a: told.append(a) or True,
    )
    desk.told = told
    yield desk
    await desk.browser.stop()


async def ok(desk, card, **params):
    reply = await desk.run(card, params)
    assert reply["ok"], reply
    return reply


async def refused(desk, code, card, **params):
    reply = await desk.run(card, params)
    assert not reply["ok"] and reply["fehler"] == code and reply["hinweis"], reply
    return reply


async def decide(desk, release: str, yes: bool = True) -> dict:
    """The person's click on the release page, then what the card answers about it."""
    await desk.releases.items[release]["page"].click("#ja" if yes else "#nein")
    for _ in range(200):
        state = await desk.run("freigabe.stand", {"freigabe": release})
        if state["zustand"] not in ("wartet", "laeuft"):
            return state
        await asyncio.sleep(0.1)
    raise AssertionError("no result")


async def no_cookies(desk):
    await ok(desk, "browser.oeffnen", seite="anzeige_aufgeben")
    look = await ok(desk, "browser.sehen", suche="Alle ablehnen")
    await ok(desk, "browser.klicken", kennung=look["elemente"][0]["kennung"])


async def draft(desk, tmp_path, **changes):
    photos = [png(tmp_path / f"foto{i}.png", (i * 60, 90, 120)) for i in range(1, 4)]
    return (await ok(desk, "entwurf.anlegen", **{**AD, "fotos": photos, **changes}))["entwurf"]


@needs_browser
@pytest.mark.parametrize("variant", ["a", "b", "c"])
async def test_a_draft_goes_online_once_and_only_after_the_click(desk, site, tmp_path, variant):
    site.variant = variant
    key = await draft(desk, tmp_path)
    # The cookie notice lies before the form; the answer names its buttons.
    before = await refused(desk, "etwas_davor", "anzeige.ausfuellen", entwurf=key)
    assert [b["name"] for b in before["knoepfe"]] == ["Alle akzeptieren", "Alle ablehnen"]
    await ok(desk, "browser.klicken", kennung=before["knoepfe"][1]["kennung"])
    filled = await ok(desk, "anzeige.ausfuellen", entwurf=key)
    assert set(filled["offen"]) == ({"direkt_kaufen"} if variant == "c" else set()), filled
    assert set(filled["ausgefuellt"]) == {*AD, "fotos"}
    # Asking twice shows one release page, and nothing is sent by asking.
    first = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    again = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    assert first["freigabe"] == again["freigabe"] and first["zustand"] == "wartet"
    assert site.sent == []
    done = await decide(desk, first["freigabe"])
    assert done["zustand"] == "erledigt" and done["ergebnis"]["anzeige"] == "300101", done
    (sent,) = site.sent
    assert {k: sent[k] for k in AD} == {**AD, "preis": "1.250", "kategorie": "Audio & Hifi"}
    assert len(sent["bilder"]) == 3 and sent["typ"] == "O"
    # Published once: neither filling nor publishing starts again.
    await refused(desk, "schon_abgeschickt", "anzeige.ausfuellen", entwurf=key)
    await refused(desk, "schon_abgeschickt", "anzeige.veroeffentlichen", entwurf=key)
    # Sent is not online: only the person's own list settles that.
    assert done["ergebnis"]["eingereicht"] and "veroeffentlicht" not in done["ergebnis"]
    states = []
    for shown in ("Bald online", "Aktiv"):
        site.ads["300101"]["zustand"] = shown
        await ok(desk, "anzeigen.liste")
        states.append((await ok(desk, "entwurf.lesen", entwurf=key))["status"])
    assert states == ["eingereicht", "online"]
    listed = await ok(desk, "anzeigen.liste")
    assert "300101" in [a["anzeige"] for a in listed["anzeigen"]] and len(site.sent) == 1


@needs_browser
async def test_no_and_a_changed_draft_publish_nothing(desk, site, tmp_path):
    await no_cookies(desk)
    key = await draft(desk, tmp_path)
    await ok(desk, "anzeige.ausfuellen", entwurf=key)
    asked = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    assert (await decide(desk, asked["freigabe"], yes=False))["zustand"] == "abgelehnt"
    asked = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    await ok(desk, "entwurf.aendern", entwurf=key, preis=900)
    late = await decide(desk, asked["freigabe"])
    assert late["ergebnis"]["fehler"] == "geaendert"
    # The form still shows the old price, so a new release is refused until it is filled again.
    wrong = await refused(desk, "formular_weicht_ab", "anzeige.veroeffentlichen", entwurf=key)
    assert wrong["felder"] == ["preis"] and site.sent == []
    filled = await ok(desk, "anzeige.ausfuellen", entwurf=key)
    assert filled["offen"] == {} and "schon" in filled["ausgefuellt"]["fotos"]


@needs_browser
async def test_a_second_ad_takes_nothing_from_the_first(desk, site, tmp_path):
    await no_cookies(desk)
    first = await draft(desk, tmp_path)
    await ok(desk, "anzeige.ausfuellen", entwurf=first)
    other = [png(tmp_path / f"lampe{i}.png", (200, i * 40, 10)) for i in range(2)]
    second = (
        await ok(
            desk,
            "entwurf.anlegen",
            **{
                **AD,
                "titel": "Stehlampe Messing",
                "kategorie": "Haus & Garten > Dekoration",
                "zustand": "Neu",
                "preis": "40",
                "preisart": "Festpreis",
                "versand": "Versand möglich",
                "fotos": other[::-1],
            },
        )
    )["entwurf"]
    assert (await ok(desk, "anzeige.ausfuellen", entwurf=second))["offen"] == {}
    page = desk.browser.page()
    shown = await page.evaluate(
        "() => ({titel: t.value, kategorie: kat, zustand, bilder: bilder.length,"
        " preis: p.value, art: document.querySelector('[name=preisart]').value,"
        " versand: document.querySelector('[name=v]:checked').value})"
    )
    assert shown == {
        "titel": "Stehlampe Messing",
        "kategorie": "Dekoration",
        "zustand": "Neu",
        "bilder": 2,
        "preis": "40",
        "art": "Festpreis",
        "versand": "1",
    }
    # The photos themselves, in their order: the first one is the title picture.
    pixel = await page.evaluate(
        """async () => { const out = []; for (const b of bilder) { const i = new Image(); i.src = b;
        await i.decode(); const c = document.createElement('canvas'); c.width = c.height = 1;
        const x = c.getContext('2d'); x.drawImage(i, 0, 0, 1, 1);
        out.push(x.getImageData(0, 0, 1, 1).data[1]) } return out }"""
    )
    assert abs(pixel[0] - 40) < 6 and pixel[1] < 6, pixel
    # Other photos in the same draft: a fresh form again, not two more.
    await ok(desk, "entwurf.aendern", entwurf=second, fotos=other[:1])
    assert (await ok(desk, "anzeige.ausfuellen", entwurf=second))["offen"] == {}
    assert await desk.browser.page().evaluate("() => bilder.length") == 1
    # What the person typed is not thrown away unasked.
    await ok(desk, "browser.oeffnen", seite="anzeige_aufgeben")
    await desk.browser.page().fill("#t", "Von Hand")
    said = await refused(desk, "formular_belegt", "anzeige.ausfuellen", entwurf=first)
    assert "Von Hand" in said["hinweis"]
    assert (await ok(desk, "anzeige.ausfuellen", entwurf=first, neu=True))["offen"] == {}
    assert site.sent == []


@needs_browser
async def test_only_what_is_ours_is_left_without_a_question(desk, site, tmp_path):
    site.variant = "c"
    await no_cookies(desk)
    first = await draft(desk, tmp_path)
    await ok(desk, "anzeige.ausfuellen", entwurf=first)
    await desk.browser.page().click("h1")  # the question comes only after a touch
    second = await draft(desk, tmp_path, titel="Stehlampe Messing")
    await ok(desk, "anzeige.ausfuellen", entwurf=second)
    assert await desk.browser.page().evaluate("() => t.value") == "Stehlampe Messing"
    await desk.browser.page().fill("#t", "Von Hand")
    await desk.browser.page().click("h1")
    said = await refused(desk, "seite_laedt_nicht", "browser.oeffnen", seite="meine_anzeigen")
    assert "verwerfen" in said["hinweis"]
    assert await desk.browser.page().evaluate("() => t.value") == "Von Hand"
    await ok(desk, "browser.oeffnen", seite="meine_anzeigen", verwerfen=True)
    assert "meine-anzeigen" in desk.browser.page().url and site.sent == []


@needs_browser
async def test_refusal_and_silence_of_the_site_are_told_apart(desk, site, tmp_path):
    await no_cookies(desk)
    key = await draft(desk, tmp_path)
    await ok(desk, "anzeige.ausfuellen", entwurf=key)
    site.reject = "Der Titel enthält ein unzulässiges Wort."
    asked = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    said = (await decide(desk, asked["freigabe"]))["ergebnis"]
    assert said["fehler"] == "seite_lehnt_ab" and site.reject in said["seite_meldet"], said
    site.reject, site.silent = "", "yes"
    asked = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    said = (await decide(desk, asked["freigabe"]))["ergebnis"]
    assert said["fehler"] == "unbestaetigt" and len(site.sent) == 1
    # Unclear is not free to repeat until the person or the list says so.
    await refused(desk, "schon_abgeschickt", "anzeige.veroeffentlichen", entwurf=key)
    assert len(site.sent) == 1


@needs_browser
async def test_own_ads_are_managed_and_read_back(desk, site):
    ads = (await ok(desk, "anzeigen.liste"))["anzeigen"]
    assert [(a["anzeige"], a["titel"], a["zustand"], a["laeuft_bis"]) for a in ads] == [
        ("300001", "Regal Eiche", "aktiv", "10.01.2027"),
        ("300002", "Lampe Messing", "aktiv", "12.01.2027"),
    ]
    for card, ad, wanted in (
        ("anzeigen.reservieren", "300002", "reserviert"),
        ("anzeigen.reservierung_aufheben", "300002", "aktiv"),
        ("anzeigen.verlaengern", "300001", "aktiv"),
        ("anzeigen.entfernen", "300001", "entfernt"),
    ):
        count = len(site.actions)
        asked = await ok(desk, card, anzeige=ad)
        assert len(site.actions) == count, card
        done = await decide(desk, asked["freigabe"])
        assert done["zustand"] == "erledigt" and done["ergebnis"]["zustand"] == wanted, done
        assert len(site.actions) == count + 1 and site.actions[-1][1] == ad
    assert list(site.ads) == ["300002"]
    missing = await refused(desk, "nicht_gefunden", "anzeigen.reservieren", anzeige="300001")
    assert missing["vorhanden"] == [{"anzeige": "300002", "titel": "Lampe Messing"}]


@needs_browser
async def test_an_own_ad_is_edited_through_a_draft(desk, site, tmp_path):
    await no_cookies(desk)
    key = await draft(desk, tmp_path)
    await ok(desk, "anzeige.ausfuellen", entwurf=key)
    await decide(desk, (await ok(desk, "anzeige.veroeffentlichen", entwurf=key))["freigabe"])
    opened = await ok(desk, "anzeigen.bearbeiten", anzeige="300101")
    assert opened["entwurf"] == key and opened["inhalt"]["beschreibung"] == AD["beschreibung"]
    await ok(desk, "entwurf.aendern", entwurf=key, preis=990)
    assert (await ok(desk, "anzeige.ausfuellen", entwurf=key))["offen"] == {}
    asked = await ok(desk, "anzeige.veroeffentlichen", entwurf=key)
    done = await decide(desk, asked["freigabe"])
    assert done["zustand"] == "erledigt", done
    assert site.ads["300101"]["preis"] == "990" and len(site.sent) == 2


@needs_browser
async def test_messages_are_read_drafted_and_sent_after_the_click(desk, site):
    (row,) = (await ok(desk, "anfragen.liste"))["anfragen"]
    assert row["von_zu"] == "Mia zu Regal Eiche" and row["ungelesen"]
    talk = await ok(desk, "anfragen.lesen", anfrage=row["anfrage"])
    assert "ist das Regal noch da?" in talk["text"]
    reply = await ok(desk, "antwort.entwerfen", text="Ja, ist noch da.")
    asked = await ok(desk, "antwort.senden", antwort=reply["antwort"])
    assert site.messages_sent == []
    done = await decide(desk, asked["freigabe"])
    assert done["ergebnis"]["gesendet"] and site.messages_sent == ["Ja, ist noch da."]
    await refused(desk, "schon_gesendet", "antwort.senden", antwort=reply["antwort"])


@needs_browser
async def test_codes_stay_with_their_control_and_never_move_to_another(desk, site):
    await ok(desk, "browser.oeffnen", seite="meine_anzeigen")
    look = await ok(desk, "browser.sehen", alles=True)
    by = {(e["name"], e.get("gehoert_zu")): e["kennung"] for e in look["elemente"]}
    lamp = by["Verlängern", "Lampe Messing"]
    shelf = by["Verlängern", "Regal Eiche"]
    assert len(set(by.values())) == len(look["elemente"])
    del site.ads["300001"]  # the row above goes away
    await ok(desk, "browser.oeffnen", seite="meine_anzeigen")
    look = await ok(desk, "browser.sehen", alles=True)
    now = {e["kennung"]: (e["name"], e.get("gehoert_zu")) for e in look["elemente"]}
    assert now[lamp] == ("Verlängern", "Lampe Messing") and shelf not in now
    await refused(desk, "kennung_weg", "browser.klicken", kennung=shelf)
    await refused(desk, "anderes_element", "browser.klicken", kennung=lamp, name="Löschen")
    # A code of an earlier page must not mean something else on the next one.
    await ok(desk, "browser.oeffnen", seite="anzeige_aufgeben")
    await refused(desk, "kennung_weg", "browser.klicken", kennung=lamp)
    assert site.actions == []


@needs_browser
async def test_the_sheet_follows_scrolling_layout_and_dialogs(desk, site):
    await ok(desk, "browser.oeffnen", seite="anzeige_aufgeben")
    page = desk.browser.page()

    async def offsets():
        await asyncio.sleep(0.5)
        return await page.evaluate(
            "() => window.__kiraBridge.drawn().map(d => {"
            " const b = window.__kiraBridge.boxOf(d.code);"
            " return [d.code, Math.abs(d.x - b.x) + Math.abs(d.y - b.y)] })"
        )

    # The cookie dialog lies on top: what is under it is marked as covered.
    look = await ok(desk, "browser.sehen")
    names = {e["name"]: e for e in look["elemente"]}
    assert names["Titel"]["verdeckt"] and "verdeckt" not in names["Alle ablehnen"]
    drawn = [code for code, _ in await offsets()]
    assert names["Titel"]["kennung"] not in drawn and names["Alle ablehnen"]["kennung"] in drawn
    await ok(desk, "browser.klicken", kennung=names["Alle ablehnen"]["kennung"])
    drawn = [code for code, _ in await offsets()]
    assert names["Titel"]["kennung"] in drawn
    for change in ("scrollTo(0, 700)", "document.body.style.paddingTop = '90px'", "scrollTo(0, 0)"):
        await page.evaluate(change)
        placed = await offsets()
        assert len(placed) > 1 and max(d for _, d in placed) < 1, change
    await ok(desk, "browser.schablone", an=False)
    assert await page.evaluate("() => window.__kiraBridge.drawn().length") >= 0
    await ok(desk, "browser.schablone", an=True)


@needs_browser
async def test_clicks_that_act_need_a_release_and_others_do_not(desk, site):
    await ok(desk, "browser.oeffnen", seite="meine_anzeigen")
    look = await ok(desk, "browser.sehen", suche="Regal Eiche", alles=True)
    code = {e["name"]: e["kennung"] for e in look["elemente"]}
    asked = await ok(desk, "browser.klicken", kennung=code["Reservieren"])
    assert asked["zustand"] == "wartet" and site.actions == []
    opened = await ok(desk, "browser.klicken", kennung=code["Mehr"])
    assert [e["name"] for e in opened["neu"]] == ["Löschen"]
    assert (await decide(desk, asked["freigabe"]))["zustand"] == "erledigt"
    assert site.actions == [("reservieren", "300001")]


@needs_browser
async def test_login_blocks_foreign_ads_and_foreign_sites_end_the_work(desk, site, tmp_path):
    key = await draft(desk, tmp_path)
    site.logged_in = False
    await refused(desk, "anmeldung_noetig", "anzeige.ausfuellen", entwurf=key)
    look = await ok(desk, "browser.sehen")
    secret = next(e for e in look["elemente"] if e.get("geheim"))
    await refused(desk, "geheim", "browser.eintragen", kennung=secret["kennung"], wert="x")
    site.logged_in, site.blocked = True, True
    await refused(desk, "seite_sperrt", "anzeigen.liste")
    site.blocked = False
    found = await ok(desk, "suche.anlegen", begriffe="Dual Plattenspieler", preis_bis=300)
    shown = await ok(desk, "suche.oeffnen", suche=found["suche"])
    assert [e["name"] for e in shown["speichern"]] == ["Suchauftrag speichern"]
    look = await ok(desk, "browser.sehen", alles=True)
    assert "Fremde" not in str(look["elemente"]) and look["ausgelassen"] == 10
    await refused(desk, "fremde_seite", "browser.oeffnen", seite="https://example.org/")


@needs_browser
async def test_photos_are_copied_without_metadata(desk, tmp_path):
    key = await draft(desk, tmp_path)
    seen = await ok(desk, "entwurf.vorschau", entwurf=key)
    assert seen["fotos_bereit"] == 3 and Path(seen["bild"]).stat().st_size > 1000
    ready = list(desk.photo_folder().iterdir())
    assert len(ready) == 3
    assert all(p.read_bytes()[:2] == b"\xff\xd8" and b"GPS" not in p.read_bytes() for p in ready)
    assert b"GPS" in (tmp_path / "foto1.png").read_bytes()
    bad = tmp_path / "kaputt.jpg"
    bad.write_bytes(b"kein Bild")
    await ok(desk, "entwurf.aendern", entwurf=key, fotos=[str(bad)])
    await refused(desk, "foto_format", "entwurf.vorschau", entwurf=key)


async def test_drafts_without_a_browser(desk, tmp_path):
    made = await ok(
        desk, "entwurf.anlegen", titel="Stuhl", preis="1.200,50 VB", preisart="geschenkt"
    )
    assert made["inhalt"]["preis"] == 1200 and made["inhalt"]["preisart"] == "Zu verschenken"
    assert {"beschreibung", "kategorie", "plz"} == set(made["fehlt"])
    twin = await ok(desk, "entwurf.anlegen", titel="stuhl")
    assert twin["gleicher_titel"] == [made["entwurf"]]
    await refused(desk, "zu_lang", "entwurf.anlegen", titel="x" * 66)
    await refused(desk, "wert_unbekannt", "entwurf.aendern", entwurf="e1", zustand="super")
    await refused(desk, "wert_unbekannt", "entwurf.aendern", entwurf="e1", plz="123")
    await refused(desk, "foto_fehlt", "entwurf.aendern", entwurf="e1", fotos=["/nicht/da.jpg"])
    wrong = await refused(desk, "angaben_falsch", "entwurf.aendern", entwurf="e1", farbe="rot")
    assert "preisart" in wrong["angaben"]
    await refused(desk, "entwurf_unvollstaendig", "anzeige.ausfuellen", entwurf="e1")
    await refused(desk, "nicht_gefunden", "entwurf.lesen", entwurf="e9")
    await ok(desk, "entwurf.loeschen", entwurf="e2")
    assert (await ok(desk, "entwurf.liste"))["anzahl"] == 1
    # A number is never given out twice.
    assert (await ok(desk, "entwurf.anlegen", titel="Tisch"))["entwurf"] == "e3"
    help_ = await ok(desk, "karten", suche="reservieren")
    assert help_["funktionen"][0]["funktion"] == "anzeigen.reservieren"
    assert "anzeigen.reservieren" in [c["karte"] for c in help_["karten"]]
    assert (await desk.run("anzeigen.reservier", {}))["fehler"] == "karte_unbekannt"


AT = "https://www.kleinanzeigen.de/s-anzeige"
MAIL = f"""<html><style>a{{}}</style><p>Neue Treffer für deinen Suchauftrag Dual Plattenspieler</p>
<table><tr><td><a href="{AT}/dual-1229/500001-172-1?utm=x"><img></a>
<a href="{AT}/dual-1229/500001-172-1">Dual 1229 Plattenspieler</a> 120 &euro; VB</td></tr>
<tr><td><a href="{AT}/dual-ersatz/500002-172-1">Dual Ersatzteile Bastler</a> 20 €</td></tr>
<tr><td><a href="{AT}/dual-teuer/500003-172-1">Dual 1229 wie neu</a> 1.450 €</td></tr>
<tr><td><a href="{AT}/dual-neu/500004-172-1">Plattenspieler Dual 1229</a> 119 €</table></html>"""


async def test_bargains_from_the_mail_of_a_saved_search(desk):
    made = await ok(
        desk,
        "suche.anlegen",
        begriffe="Dual Plattenspieler",
        preis_bis=300,
        ausschluss="Haube, OVP",
    )
    for price in (190, 200, 230):
        priced = await ok(desk, "vergleich.hinzufuegen", suche="s1", preis=price)
    assert priced["ueblich"] == {"preis": 200, "grundlage": "vergleiche", "anzahl": 3}
    taken = await ok(desk, "treffer.aufnehmen", suche=made["suche"], text=MAIL)
    assert [(e["nummer"], e["urteil"]) for e in taken["neu"]] == [
        ("500002", "prüfen"),
        ("500001", "Schnäppchen"),
    ]
    assert (
        taken["neu"][1]["ersparnis_prozent"] == 40
        and taken["neu"][1]["titel"] == "Dual 1229 Plattenspieler"
    )
    assert taken["doppelt"] == 1 and [e["grund"] for e in taken["passt_nicht"]] == ["zu teuer"]
    assert desk.told == [
        ("1 neue Treffer: Dual Plattenspieler", "Dual 1229 Plattenspieler – 120 €")
    ]
    again = await ok(desk, "treffer.aufnehmen", suche="s1", text=MAIL)
    assert again["neu"] == [] and len(desk.told) == 1
    # The same number with a lower price is news.
    cheaper = await ok(desk, "treffer.aufnehmen", suche="s1", text=MAIL.replace(" 120 ", " 90 "))
    assert [(e["preis"], e["vorher"]) for e in cheaper["neu"]] == [(90, 120)]
    assert (await ok(desk, "treffer.liste", suche="s1", nur="Schnäppchen"))["anzahl"] == 1
    await refused(desk, "keine_anzeigen", "treffer.aufnehmen", suche="s1", text="Hallo")


async def test_the_inbox_folder_is_taken_in(desk):
    await ok(desk, "suche.anlegen", begriffe="Dual Plattenspieler")
    await cards.watch_once(desk)
    (desk.inbox / "1.html").write_text(MAIL, "utf-8")
    (desk.inbox / "2.eml").write_bytes(
        b"Subject: Neue Treffer: Dual Plattenspieler\nContent-Type: text/plain; charset=utf-8\n\n"
        b"Dual CS 505 Plattenspieler\n80 EUR\nhttps://www.kleinanzeigen.de/s-anzeige/dual-cs/500009-1-1\n"
    )
    (desk.inbox / "3.txt").write_text("Etwas ganz anderes", "utf-8")
    done = {d["datei"]: d for d in await cards.watch_once(desk)}
    assert done["1.html"]["neu"] == 3 and done["2.eml"]["neu"] == 1 and not done["3.txt"]["ok"]
    assert (desk.inbox / "3.txt").exists() and not (desk.inbox / "1.html").exists()
    found = (await ok(desk, "treffer.liste", suche="s1"))["treffer"]
    assert ("Dual CS 505 Plattenspieler", 80) in [(f["titel"], f["preis"]) for f in found]


def test_which_clicks_need_a_release():
    site = Kleinanzeigen()
    button = lambda name: site.needs_release({"art": "knopf", "name": name})  # noqa: E731
    assert all(map(button, ["Anzeige aufgeben", "Löschen", "Senden", "Jetzt kaufen", "", "Ja"]))
    assert not any(map(button, ["Weiter", "Suchen", "Vorschau", "Zurück", "Mehr", "Alle ablehnen"]))
    link = {"art": "link", "name": "Anzeige aufgeben", "ziel": "https://www.kleinanzeigen.de/p"}
    assert not site.needs_release(link)
    assert site.allows("https://login.kleinanzeigen.de/x") and site.allows(site.base)
    for bad in ("https://kleinanzeigen.de.evil.org/", "http://www.kleinanzeigen.de/", "file:///x"):
        assert not site.allows(bad)


def test_photos_stay_inside_the_allowed_folders(tmp_path):
    def allowed(path):
        raise Refused("pfad_nicht_erlaubt", str(path))

    with pytest.raises(Refused, match="foto"):
        drafts.photos([png(tmp_path / "foto.png", (1, 2, 3))], allowed)


@needs_browser
async def test_chatgpt_uses_the_cards_through_mcp(tmp_path, site, monkeypatch):
    """Only the MCP tool, as the connected ChatGPT has it; the service answers over its socket."""
    import uuid

    import classifieds_site
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    from kirabridge.bridge_core.bridge import INPUTS, Bridge
    from kirabridge.bridge_core.config import Config, PrincipalConfig
    from kirabridge.browser import line, service
    from kirabridge.mcp_gateway.server import create_server

    home = tmp_path / "home"
    monkeypatch.setattr(
        classifieds_site,
        "NAV",
        classifieds_site.NAV
        + '<section><div style="width:160px;overflow:hidden;display:flex">'
        + '<button style="flex:none;width:160px">Kategorien wählen</button>'
        + '<button style="flex:none;width:160px">Musik, Filme</button></div></section>',
    )
    monkeypatch.setattr(service, "folder", lambda: home)
    photos = tmp_path / "fotos"
    photos.mkdir()
    png(photos / "1.png", (1, 2, 3))
    policy = PrincipalConfig(
        approval_mode="automatic",
        client_type="chatgpt",
        roots=[str(photos.resolve())],
        capabilities=[*INPUTS, "bridge.health", "task.read", "accessibility.action"],
    )
    bridge = Bridge(
        Config(data_dir=str(tmp_path / "state"), concurrency=2, principals={"chatgpt": policy})
    )
    serving = asyncio.create_task(service.serve(home, base=site.base, headless=True))
    await bridge.tasks.start()
    try:
        async with connect(create_server(bridge, principal="chatgpt")._mcp_server) as client:

            async def call(card, **params):
                key = uuid.uuid4().hex
                reply = await client.call_tool(
                    "action_request",
                    {
                        "request": {
                            "task_id": key,
                            "idempotency_key": key,
                            "operation": "browser.card",
                            "arguments": {"card": card, "params": params},
                        }
                    },
                )
                return reply.structuredContent

            listed = await call("karten")
            assert len(listed["result"]["karten"]) == len(cards.CARDS), listed
            made = await call("entwurf.anlegen", **{**AD, "fotos": [str(photos.resolve())]})
            assert made["result"]["entwurf"] == "e1" and made["result"]["fehlt"] == [], made
            outside = png(tmp_path / "geheim.png", (9, 9, 9))
            denied = await call("entwurf.aendern", entwurf="e1", fotos=[outside])
            assert denied.get("state") != "completed" and "path_denied" in str(denied)
            opened = await call("browser.oeffnen", seite="meine_anzeigen")
            assert opened["result"]["seite"] == "Meine Anzeigen", opened
            terms = "Kleinanzeigen Schablone sichtbare Schaltflächen browser sehen"
            found = await client.call_tool("tool_search", {"query": terms})
            (route,) = found.structuredContent["results"]
            assert route["operation"] == "browser.card"
            assert route["suggested_card"] == "browser.sehen" and "functions" not in route
            matches = await call(route["arguments"]["card"], **route["arguments"]["params"])
            chosen = matches["result"]["karten"]
            assert [c["karte"] for c in chosen] == ["browser.sehen"]
            visible = (await call(chosen[0]["karte"]))["result"]
            names = {e["name"]: e for e in visible["elemente"]}
            assert names["Kategorien wählen"]["bedienbar"] and "Musik, Filme" not in names
            clipped = await call("browser.sehen", suche="Musik, Filme")
            (item,) = clipped["result"]["elemente"]
            assert not item["bedienbar"] and not item["im_bild"]
            assert item["grund"] == "abgeschnitten" and not site.actions
            assert (await call("dienst.beenden"))["result"]["ok"]
        await asyncio.wait_for(serving, 10)
        assert not line.offered(line.address(home))
    finally:
        await bridge.tasks.stop()
        bridge.store.close()
