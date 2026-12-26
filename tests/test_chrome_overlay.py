"""The overlay in a real Chromium with the real extension and the real native host, on a made-up
site. A test opens the extension's own small window and clicks its switch, as the person does."""

import asyncio
import contextlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from classifieds_site import Site
from test_browser_cards import AD, needs_browser, png

from kirabridge.browser import line, service, surface
from kirabridge.browser.kleinanzeigen import Kleinanzeigen


# For computers made for the test: the installed Google Chrome, and another scale of the screen.
INSTALLED = os.environ.get("KIRABRIDGE_TEST_CHROME") == "installed"
SCALE = os.environ.get("KIRABRIDGE_TEST_SCALE", "")


class Chrome:
    """One Chromium as the person has it: extension loaded, the site open, the switch off."""

    def __init__(self, context, site, home, extension):
        self.context, self.site, self.home, self.extension = context, site, home, extension

    async def card(self, name, **params):
        return await service.call(name, params, home=self.home, where="chrome", seconds=60)

    async def ok(self, name, **params):
        reply = await self.card(name, **params)
        assert reply["ok"], reply
        return reply

    async def refused(self, code, name, **params):
        reply = await self.card(name, **params)
        assert not reply["ok"] and reply["fehler"] == code and reply["hinweis"], reply
        return reply

    async def popup(self):
        """The extension's window for the tab with the site."""
        worker = self.context.service_workers[0]
        tab = await worker.evaluate(
            "async base => (await chrome.tabs.query({})).find(t => t.url?.startsWith(base))?.id",
            self.site.base,
        )
        page = await self.context.new_page()
        await page.goto(f"chrome-extension://{self.extension}/popup.html?tab={tab}")
        await page.wait_for_function("() => schalter.textContent && text.textContent !== '…'")
        return page

    async def switch(self, on: bool):
        page = await self.popup()
        if (await page.get_attribute("#schalter", "aria-checked") == "true") != on:
            await page.click("#schalter")
            await page.wait_for_selector(f"#schalter[aria-checked={str(on).lower()}]")
        said = await page.inner_text("#text")
        await page.close()
        return said

    async def release_page(self):
        for _ in range(50):
            if pages := [p for p in self.context.pages if "freigabe.html" in p.url]:
                return pages[-1]
            await asyncio.sleep(0.1)
        raise AssertionError("no release page")

    async def decide(self, release, yes=True):
        await (await self.release_page()).click("#ja" if yes else "#nein")
        for _ in range(100):
            state = await self.card("freigabe.stand", freigabe=release)
            if state["zustand"] not in ("wartet", "laeuft"):
                return state
            await asyncio.sleep(0.15)
        raise AssertionError("no result")

    async def cookies_away(self):
        await self.page.click("text=Alle ablehnen")


@contextlib.contextmanager
def registry():
    """Where the test browsers look on Windows; the person's own Chrome is not touched. Only a
    computer made for the test names the installed Chrome."""
    names = (r"Google\Chrome",) if INSTALLED else ("Chromium", r"Google\Chrome for Testing")
    keys = tuple(rf"Software\{name}\NativeMessagingHosts" for name in names)
    yield keys
    if sys.platform == "win32":
        import winreg

        from kirabridge.browser.chrome.setup import NAME

        for key in keys:
            with contextlib.suppress(OSError):
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{key}\{NAME}")


@pytest.fixture
async def chrome(tmp_path):
    with registry() as keys:
        async for chrome in started(tmp_path, keys):
            yield chrome


async def started(tmp_path, keys):
    from playwright.async_api import async_playwright

    from kirabridge.browser.chrome.setup import extension_id, set_up

    # A name as people have it, with everything a start file can stumble over.
    site, home, profile = Site(), tmp_path / "Zoë & Söhne 100%", tmp_path / "profil"
    made = set_up(home, hosts=profile / "NativeMessagingHosts", keys=keys, base=site.base)
    folder = made["erweiterung"]
    manifest = json.loads(Path(folder, "manifest.json").read_text("utf-8"))
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            str(profile),
            channel="chrome" if INSTALLED else "chromium",
            headless="KIRABRIDGE_TEST_HEADED" not in os.environ,
            # In a visible window the page is as large as the window, as with a person.
            no_viewport="KIRABRIDGE_TEST_HEADED" in os.environ,
            args=[f"--force-device-scale-factor={SCALE}"] * bool(SCALE)
            + (
                ["--enable-unsafe-extension-debugging"]
                if INSTALLED
                else [f"--disable-extensions-except={folder}", f"--load-extension={folder}"]
            ),
            ignore_default_args=["--disable-extensions"] if INSTALLED else None,
        )
        if INSTALLED:  # Google's Chrome takes no extension from its command line
            session = await context.browser.new_browser_cdp_session()
            await session.send("Extensions.loadUnpacked", {"path": str(folder)})
        context.set_default_timeout(8000)
        chrome = Chrome(context, site, home, extension_id(manifest))
        chrome.page = context.pages[0]
        await chrome.page.goto(site.base + "/p-anzeige-aufgeben.html")
        for _ in range(300):
            if line.offered(line.address(home, "chrome")) and context.service_workers:
                break
            await asyncio.sleep(0.1)
        else:
            raise AssertionError((home / "chrome-dienst.log").read_text()[-2000:])
        yield chrome
        await context.close()
    site.close()


TRACE = (
    "() => [...document.documentElement.children].filter(e => !/head|body/i.test(e.tagName)).length"
)


@needs_browser
async def test_off_means_nothing_runs_and_nothing_is_read(chrome):
    assert await chrome.page.evaluate(TRACE) == 0
    for name in ("browser.sehen", "schablone.karte", "schablone.erfassen"):
        await chrome.refused("schablone_aus", name)
    state = await chrome.ok("schablone.stand")
    assert not state["bedienbar"] and state["tabs"][0]["schablone"] == "aus"
    assert "an" in (await chrome.switch(True))
    look = await chrome.ok("browser.sehen", suche="Titel")
    assert look["elemente"][0]["name"] == "Titel"
    assert await chrome.page.evaluate(TRACE) == 2  # the sheet and the strip with the switch
    assert (await chrome.ok("schablone.stand"))["bedienbar"]
    # Off by hand: at once, completely, and KiraBridge cannot undo it.
    await chrome.switch(False)
    assert await chrome.page.evaluate(TRACE) == 0
    await chrome.refused("schablone_aus", "browser.sehen")
    await chrome.refused("vom_menschen_aus", "schablone.schalten", an=True)
    await chrome.page.reload()
    await asyncio.sleep(0.6)
    assert await chrome.page.evaluate(TRACE) == 0


@needs_browser
async def test_by_voice_on_and_off_unless_forbidden(chrome):
    assert (await chrome.ok("schablone.schalten", an=True))["schablone"] == "an"
    await chrome.ok("browser.sehen")
    assert (await chrome.ok("schablone.schalten", an=False))["schablone"] == "aus"
    assert await chrome.page.evaluate(TRACE) == 0
    await chrome.ok("schablone.schalten", an="ja")
    await chrome.ok("schablone.schalten", an="aus")
    page = await chrome.popup()
    await page.uncheck("#sprache")
    await page.wait_for_timeout(200)
    await page.close()
    await chrome.refused("nicht_erlaubt", "schablone.schalten", an=True)


@needs_browser
async def test_a_login_suspends_the_sheet(chrome):
    await chrome.switch(True)
    await chrome.ok("browser.sehen")
    # A password field appears within the page.
    await chrome.page.evaluate(
        "() => { const i = document.createElement('input'); i.type = 'password'; i.id = 'pw';"
        " i.value = 'streng-geheim'; document.querySelector('main').prepend(i) }"
    )
    for _ in range(40):
        if await chrome.page.evaluate(TRACE) == 0:
            break
        await asyncio.sleep(0.05)
    assert await chrome.page.evaluate(TRACE) == 0
    said = await chrome.refused("pausiert", "browser.sehen")
    assert "geheim" not in json.dumps(said)
    await chrome.refused("pausiert", "schablone.karte")
    assert (await chrome.ok("schablone.stand"))["tabs"][0]["schablone"] == "pausiert"
    # Afterwards it goes on by itself, because the switch is still on.
    await chrome.page.evaluate("() => pw.remove()")
    await chrome.ok("browser.sehen")
    chrome.site.logged_in = False
    await chrome.page.goto(chrome.site.base + "/m-meine-anzeigen.html")
    await chrome.refused("pausiert", "browser.sehen")
    assert await chrome.page.evaluate(TRACE) == 0
    # A site that is not supported is not even named.
    await chrome.page.goto("data:text/html,<title>Bank</title><input>")
    state = await chrome.ok("schablone.stand")
    assert "Bank" not in json.dumps(state) and not state["bedienbar"]


async def new_draft(chrome, tmp_path, **changes):
    photos = [png(tmp_path / f"foto{i}.png", (i * 60, 90, 120)) for i in range(1, 4)]
    return (await chrome.ok("entwurf.anlegen", **{**AD, "fotos": photos, **changes}))["entwurf"]


@needs_browser
@pytest.mark.parametrize("variant", ["a", "b", "c"])
async def test_an_ad_in_the_persons_own_chrome(chrome, tmp_path, variant):
    chrome.site.variant = variant
    await chrome.page.reload()
    await chrome.cookies_away()
    await chrome.switch(True)
    key = await new_draft(chrome, tmp_path)
    filled = await chrome.ok("anzeige.ausfuellen", entwurf=key)
    if variant == "c":
        assert set(filled["offen"]) == {"direkt_kaufen"}, filled
        await chrome.page.evaluate("() => { dn.checked = true; hl.checked = true }")
        await chrome.refused("kostenpflichtig", "anzeige.veroeffentlichen", entwurf=key)
        await chrome.page.evaluate("() => { hl.checked = false }")
        filled = await chrome.ok("anzeige.ausfuellen", entwurf=key)  # again: the same form goes on
        assert chrome.site.visits.count("/p-anzeige-aufgeben-schritt2.html") == 1
    assert filled["offen"] == {} and set(filled["ausgefuellt"]) == {*AD, "fotos"}, filled
    asked = await chrome.ok("anzeige.veroeffentlichen", entwurf=key)
    assert asked["zustand"] == "wartet" and chrome.site.sent == []
    done = await chrome.decide(asked["freigabe"])
    assert done["zustand"] == "erledigt" and done["ergebnis"]["eingereicht"], done
    (sent,) = chrome.site.sent
    assert {k: sent[k] for k in AD} == {**AD, "preis": "1.250", "kategorie": "Audio & Hifi"}
    assert len(sent["bilder"]) == 3
    assert all(b.startswith("data:image/jpeg") and "GPS" not in b for b in sent["bilder"])
    await chrome.refused("schon_abgeschickt", "anzeige.veroeffentlichen", entwurf=key)
    ads = (await chrome.ok("anzeigen.liste"))["anzeigen"]
    assert "300101" in [a["anzeige"] for a in ads]
    assert (await chrome.ok("entwurf.lesen", entwurf=key))["status"] == "online"


@needs_browser
async def test_a_category_that_does_not_fit_is_said_and_another_takes_a_fresh_form(
    chrome, tmp_path
):
    chrome.site.variant = "c"
    await chrome.page.reload()
    await chrome.cookies_away()
    await chrome.switch(True)
    key = await new_draft(chrome, tmp_path, kategorie="Haus & Garten > Dekoration", zustand="Gut")
    said = await chrome.refused("kategorie", "anzeige.ausfuellen", entwurf=key)
    assert said["moeglich"] == ["Vasen", "Dekoration"]
    await chrome.ok("entwurf.aendern", entwurf=key, kategorie="Haus & Garten > Möbel")
    said = await chrome.refused("kategorie", "anzeige.ausfuellen", entwurf=key)
    assert "Uhren (Wand/Tisch)" in said["moeglich"]
    await chrome.ok("entwurf.aendern", entwurf=key, kategorie="Haus & Garten > Uhren (Wand/Tisch)")
    assert set((await chrome.ok("anzeige.ausfuellen", entwurf=key))["offen"]) == {"direkt_kaufen"}
    assert await chrome.page.evaluate("() => [kat, zustand]") == ["Uhren (Wand/Tisch)", "Gut"]
    # The draft changes: the form of before is not published, filling starts with a fresh one.
    await chrome.ok("entwurf.aendern", entwurf=key, kategorie="Haus & Garten > Dekoration > Vasen")
    await chrome.refused("formular_weicht_ab", "anzeige.veroeffentlichen", entwurf=key)
    await chrome.ok("entwurf.aendern", entwurf=key, versand="Versand möglich")
    still_open = (await chrome.ok("anzeige.ausfuellen", entwurf=key))["offen"]
    assert set(still_open) == {"direkt_kaufen", "versandmethoden"}
    assert "5,90" in still_open["versandmethoden"]
    assert await chrome.page.evaluate("() => [kat, bilder.length]") == ["Vasen", 3]
    assert chrome.site.sent == []


@needs_browser
async def test_leaving_a_filled_form_asks_only_about_what_the_person_typed(chrome, tmp_path):
    chrome.site.variant = "c"
    await chrome.page.reload()
    await chrome.cookies_away()
    await chrome.switch(True)
    asked = []

    async def seen(dialog):
        asked.append(dialog.type)
        await dialog.accept()

    chrome.page.on("dialog", seen)
    first = await new_draft(chrome, tmp_path)
    await chrome.ok("anzeige.ausfuellen", entwurf=first)
    await chrome.page.click("h1")  # Chrome asks only after the person touched the page
    await asyncio.sleep(1.3)
    second = await new_draft(chrome, tmp_path, titel="Stehlampe Messing")
    await chrome.ok("anzeige.ausfuellen", entwurf=second)
    assert asked == [] and await chrome.page.evaluate("() => t.value") == "Stehlampe Messing"
    await chrome.page.click("h1")
    await asyncio.sleep(1.3)
    await chrome.ok("browser.oeffnen", seite="meine_anzeigen", verwerfen=True)
    assert asked == []
    # Without that word the question stays: here somebody typed.
    await chrome.ok("browser.oeffnen", seite="/p-anzeige-aufgeben-schritt2.html")
    await chrome.page.fill("#t", "Von Hand")
    await chrome.page.click("h1")
    await asyncio.sleep(1.3)
    await chrome.ok("browser.oeffnen", seite="meine_anzeigen")
    assert asked == ["beforeunload"]


@needs_browser
async def test_managing_no_by_window_and_a_second_draft(chrome, tmp_path):
    await chrome.cookies_away()
    await chrome.switch(True)
    first = await new_draft(chrome, tmp_path)
    await chrome.ok("anzeige.ausfuellen", entwurf=first)
    one = png(tmp_path / "lampe.png", (200, 10, 10))
    second = await new_draft(chrome, tmp_path, titel="Stehlampe", fotos=[one], zustand="Neu")
    assert (await chrome.ok("anzeige.ausfuellen", entwurf=second))["offen"] == {}
    assert await chrome.page.evaluate("() => [t.value, zustand, bilder.length]") == [
        "Stehlampe",
        "Neu",
        1,
    ]
    asked = await chrome.ok("anzeige.veroeffentlichen", entwurf=second)
    assert (await chrome.decide(asked["freigabe"], yes=False))["zustand"] == "abgelehnt"
    asked = await chrome.ok("anzeigen.reservieren", anzeige="300002")
    await (await chrome.release_page()).close()
    await asyncio.sleep(0.4)
    assert (await chrome.card("freigabe.stand", freigabe=asked["freigabe"]))["zustand"] == (
        "abgelehnt"
    )
    assert chrome.site.sent == [] and chrome.site.actions == []
    asked = await chrome.ok("anzeigen.reservieren", anzeige="300002")
    done = await chrome.decide(asked["freigabe"])
    assert done["ergebnis"]["zustand"] == "reserviert", done
    assert chrome.site.actions == [("reservieren", "300002")]


@needs_browser
async def test_the_person_goes_first_and_covered_is_not_clicked(chrome):
    await chrome.switch(True)
    look = await chrome.ok("browser.sehen", alles=True)
    code = {e["name"]: e["kennung"] for e in look["elemente"]}
    # The cookie notice lies on top of the form.
    await chrome.refused("nicht_klickbar", "browser.eintragen", kennung=code["Titel"], wert="x")
    await chrome.cookies_away()
    before = asyncio.get_running_loop().time()
    await chrome.page.click("#b")
    await chrome.page.keyboard.type("Meins")
    await chrome.ok("browser.eintragen", kennung=code["Titel"], wert="Regal")
    assert asyncio.get_running_loop().time() - before > 1.1
    assert await chrome.page.evaluate("() => [b.value, t.value]") == ["Meins", "Regal"]


@needs_browser
async def test_a_map_is_learned_recognised_and_checked(chrome):
    await chrome.cookies_away()
    await chrome.switch(True)
    await chrome.page.fill("#t", "Privater Titel")
    await chrome.refused("karte_fehlt", "schablone.karte")
    made = await chrome.ok("schablone.erfassen")
    assert (made["karte_der_seite"], made["version"]) == ("p-anzeige-aufgeben", 1)
    stored = next((chrome.home / "bedienkarten").rglob("*.json")).read_text()
    assert "Privater Titel" not in stored and '"feld.titel"' in stored
    assert (await chrome.ok("schablone.erfassen"))["ergebnis"] == "unveraendert"
    named = await chrome.ok(
        "schablone.benennen",
        karte="p-anzeige-aufgeben",
        element="knopf.vorschau",
        funktion="Anzeige ansehen",
    )
    assert named["funktion"] == "Anzeige ansehen"

    loaded = await chrome.ok("schablone.karte", suche="titel")
    assert loaded["passt"] and loaded["darstellung_anders"] == [] and loaded["verschoben"] == 0
    (title,) = [e for e in loaded["elemente"] if e["id"] == "feld.titel"]
    assert title["funktion"] == "Anzeige: titel" and title["sichtbar"]
    box = await chrome.page.locator("#t").bounding_box()
    middle = [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2]
    assert max(abs(a - b) for a, b in zip(title["seite"], middle, strict=True)) < 1

    # Another window size: the same map, noticed as shown differently, places read afresh.
    await chrome.page.set_viewport_size({"width": 700, "height": 600})
    smaller = await chrome.ok("schablone.karte", suche="titel")
    assert smaller["passt"] and {"breite", "hoehe"} <= set(smaller["darstellung_anders"])
    # The page changes: it is said, and a new version keeps the name the person gave.
    await chrome.page.evaluate(
        "() => { for (let i = 0; i < 6; i++) { const k = document.createElement('button');"
        " k.textContent = 'Neu ' + 'abcdef'[i]; document.querySelector('main').prepend(k) } }"
    )
    changed = await chrome.ok("schablone.karte")
    assert not changed["passt"] and len(changed["neu"]) == 6
    again = await chrome.ok("schablone.erfassen")
    assert again["ergebnis"] == "neue_version" and again["version"] == 3
    loaded = await chrome.ok("schablone.karte", suche="ansehen")
    assert [e["id"] for e in loaded["elemente"]] == ["knopf.vorschau"]
    # Lists: one entry for all rows, no titles of ads.
    await chrome.ok("browser.oeffnen", seite="meine_anzeigen")
    await chrome.ok("schablone.erfassen")
    listed = next((chrome.home / "bedienkarten").rglob("m-meine-anzeigen.json")).read_text()
    assert "zeile.knopf.verlaengern" in listed and "Regal" not in listed


def test_a_map_keeps_nothing_people_wrote():
    """As met on the real site: search texts in button names, titles of ads outside of lists."""

    def row(name, art="knopf", **more):
        place = {"x": 0, "y": 0, "breite": 9, "hoehe": 9, "fest": False, "frei": True}
        return {"name": name, "art": art, "kennung": "K1", "gruppe": "", "html": ""} | {
            "in_zeile": True, **place, **more
        }  # fmt: skip

    out = {"in_zeile": False}
    base = "https://www.kleinanzeigen.de"
    rows = [
        row("Suchauftrag Geheimwunsch in Berlin löschen"),
        row("Suchauftrag Zweitwunsch in ganz Deutschland"),
        row("Mitteilungen aktivieren", "auswahl"),
        row("Mitteilungen aktivieren", "auswahl"),
        row("Mia Muster"),
        row("Elektronik", "link", hier=True, ziel=base + "/p-anzeige-aufgeben.html#?path=161"),
        row("Haustiere", rahmen=True),
        row("Mein Regal", "link", ziel=base + "/s-anzeige/regal/1234567-1"),
        row("Musiker gesucht", "link", ziel=base + "/zur-anzeige/1234567890", **out),
        row("Mac Studio Berlin", "link", ziel=base + "/s-berlin/mac-studio/k0l3331", **out),
        row("Autos", "link", ziel=base + "/s-autos/c216", **out),
        row(
            "Gitarre im Gespräch", "link", rahmen=True, ziel=base + "/zur-anzeige/123456789", **out
        ),
        row("Hilfe", "link", ziel="https://hilfe.example.org/neu?form=28014864126", **out),
        row("Senden", **out),
    ]
    view = {"breite": 100, "hoehe": 100}
    made = surface.controls(rows, view, lambda name: "", lambda about: "löschen" in about["name"])
    assert [e["id"] for e in made] == [
        "zeile.knopf.loeschen",
        "zeile.knopf.ohne-namen",
        "zeile.auswahl.mitteilungen-aktivieren",
        "link.elektronik",
        "knopf.haustiere",
        "link.autos",
        "link.hilfe",
        "knopf.senden",
    ]
    assert made[0]["wirkung"] == "freigabe"
    for text in ("wunsch", "Mia", "Regal", "Musiker", "Studio", "Gitarre"):
        assert text not in str(made)


@needs_browser
async def test_a_refused_click_leaves_the_draft_open_and_the_strip_makes_way(chrome, tmp_path):
    await chrome.cookies_away()
    await chrome.switch(True)
    key = await new_draft(chrome, tmp_path)
    await chrome.ok("anzeige.ausfuellen", entwurf=key)
    asked = await chrome.ok("anzeige.veroeffentlichen", entwurf=key)
    await chrome.page.evaluate(
        "() => { const d = document.createElement('div'); d.id = 'davor';"
        " d.style.cssText = 'position:fixed;inset:0;background:#0008;z-index:9';"
        " document.body.append(d) }"
    )
    done = await chrome.decide(asked["freigabe"])
    assert done["ergebnis"]["fehler"] == "nicht_klickbar" and chrome.site.sent == []
    assert (await chrome.ok("entwurf.lesen", entwurf=key))["status"] == "entwurf"
    await chrome.page.evaluate("() => davor.remove()")
    # At the end of the page the strip would lie on the button; it goes elsewhere.
    await chrome.page.evaluate("() => scrollTo(0, 99999)")
    await asyncio.sleep(1)
    on_top = await chrome.page.evaluate(
        "() => { const r = ab.getBoundingClientRect();"
        " return document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2).id }"
    )
    assert on_top == "ab"
    asked = await chrome.ok("anzeige.veroeffentlichen", entwurf=key)
    assert (await chrome.decide(asked["freigabe"]))["zustand"] == "erledigt"


@needs_browser
async def test_opening_the_site_when_no_tab_has_it(chrome):
    """Hands-free: open the site, switch on, work. Opening alone never switches on."""
    await chrome.page.goto("about:blank")
    await chrome.refused("kein_tab", "browser.sehen")
    opened = await chrome.ok("browser.oeffnen", seite="meine_anzeigen")
    assert opened["wartet_auf"] == "schablone_aus" and opened["seite"] == "Meine Anzeigen"
    await chrome.ok("schablone.schalten", an=True)
    assert (await chrome.ok("anzeigen.liste"))["anzahl"] == 2
    # The other tab was left as it was, and going on happens in the same tab.
    assert chrome.page.url == "about:blank"
    count = len(chrome.context.pages)
    await chrome.ok("browser.oeffnen", seite="nachrichten")
    assert len(chrome.context.pages) == count
    await chrome.refused("fremde_seite", "browser.oeffnen", seite="https://example.org/")


async def test_not_connected_is_said_and_starts_nothing(tmp_path):
    reply = await service.call("anzeigen.liste", home=tmp_path, where="chrome")
    assert reply["fehler"] == "chrome_nicht_verbunden" and not list(tmp_path.iterdir())


VIEW = {
    **{"breite": 1000, "hoehe": 800, "dpr": 2.5, "zoom": 1.25, "scroll_x": 0, "scroll_y": 100},
    "fenster": {"x": 40, "y": 30, "breite": 1250, "hoehe": 1090},
    "bildschirm": {"id": "1"},
}


def test_places_on_the_screen_follow_zoom_window_and_scale():
    screen = surface.on_screen(VIEW)
    # 1090 high, the page 800 * 1.25: 90 points of bars above it.
    assert (screen["x"], screen["y"], screen["sicher"], screen["pixel"]) == (
        40,
        120,
        "berechnet",
        2,
    )
    entry = {"id": "k", "kennung": "K1", "relativ": [0.1, 0.25, 0.2, 0.05], "frei": True}
    spot = surface.place(entry, VIEW, screen)
    assert spot["seite"] == [200, 120] and spot["bildschirm"] == [290, 270]
    fixed = surface.place({**entry, "fest": True}, VIEW, screen)
    assert fixed["seite"] == [200, 220]
    # Moved to another screen with another scale.
    moved = {**VIEW, "dpr": 1.25, "fenster": {**VIEW["fenster"], "x": -1500, "y": 200}}
    assert surface.place(entry, moved, surface.on_screen(moved))["bildschirm"] == [-1250, 440]
    assert surface.on_screen(moved)["pixel"] == 1


def test_an_unsure_window_gives_no_place():
    agreed = surface.on_screen(VIEW, dict(VIEW["fenster"], x=41))
    assert agreed["window_service"] == "stimmt überein"
    other = surface.on_screen(VIEW, dict(VIEW["fenster"], x=400))
    assert other["sicher"] == "unbekannt" and "Window-Service" in other["grund"]
    panel = {**VIEW, "breite": 700}  # a side panel takes room beside the page
    assert surface.on_screen(panel)["sicher"] == "unbekannt"
    entry = {"id": "k", "kennung": "K1", "relativ": [0.1, 0.25, 0.2, 0.05], "frei": True}
    assert "bildschirm" not in surface.place(entry, panel, surface.on_screen(panel))
    # The pointer once moved over the page settles it.
    mouse = {"sx": 440, "sy": 345, "cx": 100, "cy": 180}
    measured = surface.on_screen({**panel, "maus": mouse})
    assert (measured["sicher"], measured["x"], measured["y"]) == ("gemessen", 315, 120)


def test_states_name_no_ad_and_maps_no_person():
    assert surface.state_of("https://x/p-anzeige-bearbeiten.html?adId=123456") == (
        "p-anzeige-bearbeiten"
    )
    assert surface.state_of("https://x/m-nachrichten.html/99887766") == "m-nachrichten-einzeln"
    assert surface.state_of("https://x/") == "start"
    row = {"art": "knopf", "gruppe": "", "in_zeile": False, "html": "", "fest": False}
    row |= {"x": 0, "y": 0, "breite": 10, "hoehe": 10, "frei": True, "kennung": "K1"}
    site = Kleinanzeigen()
    rows = [{**row, "name": n} for n in ("mia@example.org", "0151 2345678", "Löschen")]
    made = surface.controls(rows, VIEW, site.meaning, site.needs_release)
    assert [e["name"] for e in made] == ["", "", "Löschen"] and made[2]["wirkung"] == "freigabe"
