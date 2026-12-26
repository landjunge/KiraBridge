"""Several tabs at once: work stays in its tab, and nothing slips into another one."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_browser_cards import needs_browser
from test_chrome_overlay import chrome, new_draft  # noqa: F401 - the fixture

from kirabridge.browser.chrome.tab import ChromeTab, Tab
from kirabridge.browser.kleinanzeigen import Kleinanzeigen
from kirabridge.browser.store import Refused

FORM = "/p-anzeige-aufgeben.html"


class Fake:
    """Answers for the extension: a list of tabs the test changes."""

    def __init__(self, *tabs):
        self.tabs, self.asked = {t["id"]: t for t in tabs}, []

    async def ask(self, op, **args):
        self.asked.append((op, args))
        if op == "tabs":
            return [dict(t) for t in self.tabs.values()]
        return True


def about(key, state="an", last=0, since=0, url="https://www.kleinanzeigen.de/"):
    more = {"aktiv": False, "zuletzt": last, "zustand": state, "seit": since}
    return {"id": key, "url": url, "titel": f"Seite {key}", **more}


async def desk_with(tmp_path, *tabs):
    fake = Fake(*tabs)
    browser = ChromeTab(tmp_path, Kleinanzeigen(), fake)
    await browser.prepare()
    return browser, fake


async def test_the_first_tab_is_the_one_looked_at_last(tmp_path):
    browser, fake = await desk_with(
        tmp_path, about(7, last=1), about(8, last=5), about(9, "aus", 9)
    )
    assert browser.page().id == 8
    fake.tabs[7]["zuletzt"] = 50  # looking elsewhere does not move the work, it is only told
    fake.tabs[7]["aktiv"] = True
    await browser.prepare()
    assert browser.page().id == 8 and browser.tell() == {"im_reiter": 2, "mensch_sieht_reiter": 1}


@pytest.mark.parametrize("how", ["closed", "off", "elsewhere"])
async def test_no_other_tab_takes_the_place_of_a_lost_one(tmp_path, how):
    browser, fake = await desk_with(tmp_path, about(7, last=9), about(8))
    if how == "closed":
        del fake.tabs[7]
    else:
        fake.tabs[7].update(
            {"zustand": "aus"} if how == "off" else {"zustand": "pausiert", "url": ""}
        )
    for _ in range(3):  # asking again does not help either
        await browser.prepare()
        assert browser.active.id == 7
    if how == "closed":
        with pytest.raises(Refused) as said:
            browser.page()
        assert said.value.code == "reiter_weg"
        assert said.value.more["eingeschaltet"] == [{"reiter": 2, "seite": "Seite 8"}]
    if how != "off":
        with pytest.raises(Refused):
            await browser.go("https://www.kleinanzeigen.de/m-meine-anzeigen.html")
        assert not [a for a in fake.asked if a[0] == "gehe"]
    browser.choose(browser.pages()[-1])
    await browser.prepare()
    assert browser.page().id == 8


async def test_a_tab_the_person_switched_on_since_is_taken(tmp_path):
    browser, fake = await desk_with(tmp_path, about(7, last=9), about(8, "aus"))
    fake.tabs[8].update(zustand="an", seit=browser.used + 1000)
    fake.tabs[7].update(zustand="aus", seit=browser.used + 5000)
    await browser.prepare()
    assert browser.page().id == 7  # that one was on before: which is meant is not known
    fake.tabs[8]["seit"] = browser.used + 9000
    await browser.prepare()
    assert browser.page().id == 8


async def test_after_closing_only_a_tab_switched_on_later_is_taken(tmp_path):
    browser, fake = await desk_with(tmp_path, about(7, last=9), about(8, "aus"))
    del fake.tabs[7]
    await browser.event({"ereignis": "tab_zu", "tab": 7})
    fake.tabs[8].update(zustand="an", seit=browser.met[7].closed + 1000)
    await browser.prepare()
    assert browser.page().id == 8


async def test_a_number_stays_and_is_never_given_twice(tmp_path):
    browser, fake = await desk_with(tmp_path, about(7), about(8), about(9))
    del fake.tabs[7]
    fake.tabs = dict(reversed(fake.tabs.items()))
    fake.tabs[5] = about(5)
    await browser.prepare()
    assert {t.id: t.number for t in browser.pages()} == {8: 2, 9: 3, 5: 4}


def test_codes_of_two_tabs_never_look_alike():
    marks = [Tab(None, about(n), n).mark for n in range(1, 800)]
    assert marks[:3] == ["", "a", "b"] and marks[26:28] == ["z", "aa"]
    assert len(set(marks)) == len(marks)


# ---- in a real Chromium ----
async def tab_of(chrome, page):  # noqa: F811
    old = await page.title()
    await page.evaluate("n => { document.title = n }", f"T{id(page)}")
    key = await chrome.context.service_workers[0].evaluate(
        "async n => (await chrome.tabs.query({})).find(t => t.title === n)?.id", f"T{id(page)}"
    )
    await page.evaluate("n => { document.title = n }", old)
    return key


async def flip(chrome, page, on):  # noqa: F811
    """The person's click on the switch of exactly this tab."""
    key, own = await tab_of(chrome, page), await chrome.context.new_page()
    await own.goto(f"chrome-extension://{chrome.extension}/popup.html?tab={key}")
    await own.wait_for_function("() => schalter.textContent && text.textContent !== '…'")
    if (await own.get_attribute("#schalter", "aria-checked") == "true") != on:
        await own.click("#schalter")
        await own.wait_for_selector(f"#schalter[aria-checked={str(on).lower()}]")
    await own.close()
    return key


async def second(chrome):  # noqa: F811
    """Work is under way in the first tab, then the same form is switched on in another."""
    await chrome.cookies_away()
    await flip(chrome, chrome.page, True)
    title = (await chrome.ok("browser.sehen", suche="Titel"))["elemente"][0]["kennung"]
    other = await chrome.context.new_page()
    await other.goto(chrome.site.base + FORM)
    await flip(chrome, other, True)
    await other.bring_to_front()
    return other, title


@needs_browser
async def test_a_code_works_in_its_own_tab_only(chrome):  # noqa: F811
    other, title = await second(chrome)
    # The other tab lies in front, the work goes on behind it.
    done = await chrome.ok("browser.eintragen", kennung=title, wert="Regal")
    assert done["im_reiter"] == 1 and done["mensch_sieht_reiter"] == 2
    assert [await p.input_value("#t") for p in (chrome.page, other)] == ["Regal", ""]
    chosen = await chrome.ok("browser.reiter", reiter=2)
    assert chosen["reiter"] == 2 and chosen["schablone"] in ("an", "arbeitet")
    await chrome.refused("kennung_weg", "browser.eintragen", kennung=title, wert="falsch")
    there = (await chrome.ok("browser.sehen", suche="Titel"))["elemente"][0]["kennung"]
    await chrome.ok("browser.eintragen", kennung=there, wert="Lampe")
    await chrome.ok("browser.reiter", reiter=1)
    await chrome.refused("kennung_weg", "browser.eintragen", kennung=there, wert="falsch")
    await chrome.ok("browser.eintragen", kennung=title, wert="Regal Eiche")
    assert [await p.input_value("#t") for p in (chrome.page, other)] == ["Regal Eiche", "Lampe"]


@needs_browser
async def test_a_closed_tab_is_said_and_the_other_left_alone(chrome):  # noqa: F811
    other, title = await second(chrome)
    await chrome.page.close()
    said = await chrome.refused("reiter_weg", "browser.eintragen", kennung=title, wert="x")
    assert [t["reiter"] for t in said["eingeschaltet"]] == [2]
    await chrome.refused("reiter_weg", "browser.oeffnen", seite="nachrichten")
    await chrome.refused("reiter_weg", "anzeigen.liste")
    assert not (await chrome.ok("schablone.stand"))["bedienbar"]
    assert other.url.endswith(FORM) and await other.input_value("#t") == ""
    await chrome.ok("browser.reiter", reiter=2)
    await chrome.ok("browser.oeffnen", seite="nachrichten")
    assert "nachrichten" in other.url


@needs_browser
async def test_off_or_on_another_site_moves_nothing_elsewhere(chrome):  # noqa: F811
    other, title = await second(chrome)
    await flip(chrome, chrome.page, False)
    said = await chrome.refused("schablone_aus", "browser.eintragen", kennung=title, wert="x")
    assert said["reiter"] == 1 and [t["reiter"] for t in said["eingeschaltet"]] == [2]
    await flip(chrome, chrome.page, True)
    await chrome.ok("browser.sehen")
    await chrome.page.goto("data:text/html,<title>Bank</title>")
    await chrome.refused("reiter_weg", "browser.oeffnen", seite="nachrichten")
    await chrome.refused("pausiert", "browser.sehen")
    assert other.url.endswith(FORM) and chrome.page.url.startswith("data:")
    # Back on the site, the same tab goes on by itself.
    await chrome.page.goto(chrome.site.base + FORM)
    assert (await chrome.ok("browser.sehen"))["im_reiter"] == 1


@needs_browser
async def test_a_chosen_tab_that_is_off_stays_chosen(chrome):  # noqa: F811
    other, _ = await second(chrome)
    await flip(chrome, other, False)
    assert (await chrome.ok("browser.reiter", reiter=2))["schablone"] == "aus"
    await chrome.refused("schablone_aus", "browser.sehen")
    await chrome.refused("vom_menschen_aus", "schablone.schalten", an=True)
    # Another tab is switched by its number.
    third = await chrome.context.new_page()
    await third.goto(chrome.site.base + FORM)
    assert (await chrome.ok("schablone.schalten", an=True, reiter=3))["schablone"] == "an"
    assert (await chrome.ok("browser.sehen"))["im_reiter"] == 3
    await chrome.refused("nicht_gefunden", "browser.reiter", reiter=9)


@needs_browser
async def test_a_link_into_a_new_tab_is_told(chrome):  # noqa: F811
    await chrome.cookies_away()
    await flip(chrome, chrome.page, True)
    await chrome.page.evaluate(
        "() => document.querySelector('main').insertAdjacentHTML('afterbegin',"
        " '<a href=\"/m-meine-anzeigen.html\" target=_blank>Neu auf</a>')"
    )
    code = (await chrome.ok("browser.sehen", suche="Neu auf"))["elemente"][0]["kennung"]
    done = await chrome.ok("browser.klicken", kennung=code)
    (new,) = done["neuer_reiter"]
    assert (new["reiter"], new["schablone"]) == (2, "aus")
    assert (await chrome.ok("browser.sehen"))["im_reiter"] == 1


@needs_browser
async def test_a_release_acts_in_the_tab_it_was_asked_for(chrome):  # noqa: F811
    other, _ = await second(chrome)
    asked = await chrome.ok("anzeigen.reservieren", anzeige="300001")
    await chrome.ok("browser.reiter", reiter=2)
    done = await chrome.decide(asked["freigabe"])
    assert done["ergebnis"]["zustand"] == "reserviert", done
    assert other.url.endswith(FORM) and chrome.site.actions == [("reservieren", "300001")]
    assert (await chrome.ok("browser.sehen"))["im_reiter"] == 2
    # Its tab is closed before the click: nothing happens, in no tab.
    await chrome.ok("browser.reiter", reiter=1)
    asked = await chrome.ok("anzeigen.reservieren", anzeige="300002")
    await chrome.ok("browser.reiter", reiter=2)
    await chrome.page.close()
    done = await chrome.decide(asked["freigabe"])
    assert done["ergebnis"]["fehler"] == "reiter_weg" and len(chrome.site.actions) == 1
    assert other.url.endswith(FORM)


@needs_browser
async def test_a_tab_does_not_fall_asleep_and_is_woken_if_it_did(chrome):  # noqa: F811
    other, _ = await second(chrome)
    key = await tab_of(chrome, chrome.page)
    worker = chrome.context.service_workers[0]
    kept = "async i => (await chrome.tabs.get(i)).autoDiscardable"
    assert await worker.evaluate(kept, key) is False
    # Really discarding ends this test browser, so Chrome's word on it is given here.
    await chrome.page.evaluate("() => { window.old = true }")
    await worker.evaluate(
        "i => { const get = chrome.tabs.get.bind(chrome.tabs); let asleep = true;"
        " chrome.tabs.get = async k => { const t = await get(k);"
        " if (k === i && asleep) { asleep = false; return {...t, discarded: true} } return t } }",
        key,
    )
    look = await chrome.ok("browser.sehen", suche="Titel")
    assert look["im_reiter"] == 1 and look["elemente"][0]["name"] == "Titel"
    assert not await chrome.page.evaluate("() => !!window.old")  # it was loaded anew
    assert await other.input_value("#t") == ""
    await chrome.ok("schablone.schalten", an=False)
    assert await worker.evaluate(kept, key) is True
