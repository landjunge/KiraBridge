"""Websites under their headings in the app cards view: each once, one search over all of them."""

import json
import re
from pathlib import Path

import pytest
from test_browser_cards import needs_browser

from kirabridge.browser import finding

HEADINGS = [
    "Social Media",
    "Kommunikation",
    "Marktplätze",
    "Kreativ & Medien",
    "KI & Entwicklung",
]
ASSETS = Path(__file__).parents[1] / "src/kirabridge/console_assets"


def test_every_website_stands_once_under_its_heading():
    sites = {s["name"]: s for s in finding.menu()}
    assert sites["Discord"]["rubrik"] == "Kommunikation"
    assert sites["Kleinanzeigen"]["rubrik"] == "Marktplätze"
    assert len(finding.menu()) == len(sites)
    assert sum(len(s["funktionen"]) for s in sites.values()) == len(finding.functions())


def test_the_search_goes_through_all_headings():
    found = {s["name"]: s["rubrik"] for s in finding.menu("Nachricht")}
    assert found.items() >= {"Discord": "Kommunikation", "Quoka": "Marktplätze"}.items()
    assert found.items() >= {"LinkedIn": "Social Media", "Telegram": "Kommunikation"}.items()
    only = finding.menu("Discord Störung")
    assert [s["name"] for s in only] == ["Discord"]
    assert "gestört" in only[0]["funktionen"][0]["titel"]["de"]
    assert len(finding.menu("Discord")[0]["funktionen"]) == 5
    assert finding.menu("Quastenflosser") == []


@pytest.fixture
def section():
    """The card view on its own: its markup and its code, with made-up answers of the service."""
    from playwright.sync_api import sync_playwright

    page_source = (ASSETS / "center.html").read_text("utf-8")
    view = re.search(r'<section class="view" id="appcards".*?</section>', page_source, re.S)[0]
    code = (ASSETS / "center.js").read_text("utf-8")
    start = code.index("function bindAppCards(){")
    code = code[start : code.index("\nbindAppCards();", start)]
    asked = {q: finding.menu(q) for q in ("", "Nachricht", "Quastenflosser")}
    with sync_playwright() as play:
        browser = play.chromium.launch()
        page = browser.new_page()
        page.set_content(view.replace(" hidden aria", " aria") + '<button id="cards-tab"></button>')
        page.evaluate(
            """([code, menus]) => {
            window.lang = "de";
            const observe = async url => { const at = new URL(url, "http://x");
              if (at.pathname === "/api/website-cards")
                return {websites: menus[at.searchParams.get("query")]};
              return {results: [], apps: [{card_id: "a", app: "Notizen", actions: 1}], total: 1,
                next_offset: null, adapters: true, runner: true, icons: {}}; };
            const $ = id => document.getElementById(id);
            const localized = (de, en) => window.lang === "de" ? de : en;
            const node = (tag, text, kind) => { const n = document.createElement(tag);
              if (text !== undefined) n.textContent = text;
              if (kind) n.className = kind; return n; };
            new Function("$", "localized", "node", "observe", "api", code + ";bindAppCards()")(
              $, localized, node, observe, observe);
            window.dispatchEvent(new Event("kb-cards-open")); }""",
            [code, json.loads(json.dumps(asked))],
        )
        yield page
        browser.close()


@needs_browser
def test_the_view_shows_headings_and_opens_what_the_search_finds(section):
    box = section.locator("#cards-websites")
    box.locator("h4").first.wait_for()
    assert box.locator("h4").all_text_contents() == HEADINGS
    assert box.locator("details[open]").count() == 0
    section.fill("#cards-search", "Nachricht")
    box.locator("details[open]").nth(1).wait_for()
    assert "nur geübt" in box.inner_text()
    section.select_option("#cards-effect", "destructive")
    box.wait_for(state="hidden")
    section.select_option("#cards-effect", "")
    box.wait_for(state="visible")
    section.select_option("#cards-app", "a")
    box.wait_for(state="hidden")
