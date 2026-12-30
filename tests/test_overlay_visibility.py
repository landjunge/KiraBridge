"""Visible controls, not just DOM boxes. All pages are offline Chromium fixtures."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from kirabridge.browser.cards import approved_click, browser_look
from kirabridge.browser.session import overlay_source

playwright = pytest.importorskip("playwright.async_api")

TABS = (
    "Musik, Filme & Bücher",
    "Eintrittskarten & Tickets",
    "Dienstleistungen",
    "Verschenken & Tauschen",
    "Unterricht & Kurse",
)
RAIL = (
    """
<style>
body {margin:0}
#rail {display:flex; width:140px; overflow:hidden; border:4px solid}
#rail button {flex:0 0 140px; height:48px}
</style>
<button>Kategorie auswählen – Alle Kategorien</button>
"""
    + "<button>Füller</button>" * 13
    + """
<section><div id="rail"><button>Erster</button>
"""
    + "".join(f"<button>{name}</button>" for name in TABS)
    + "</div></section>"
)


@pytest.fixture
async def page():
    async with playwright.async_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Chromium for Playwright is missing")
        browser = await pw.chromium.launch(headless=True)
        try:
            yield await browser.new_page(viewport={"width": 1200, "height": 700}, offline=True)
        finally:
            await browser.close()


async def install(page, html):
    await page.set_content(html)
    await page.evaluate(overlay_source(), {"start": 44091, "show": True})


async def read(page, query=""):
    view = await page.evaluate("() => __kiraBridge.look()")
    desk = SimpleNamespace(browser=SimpleNamespace(settle=AsyncMock(return_value=view)))
    result = await browser_look(desk, suche=query)
    return {i["kennung"]: i for i in result["elemente"]}


async def test_horizontal_rail_clips_five_buttons_inside_viewport(page):
    await install(page, RAIL)
    rows = await read(page, "K441")
    codes = [f"K{n}" for n in range(44106, 44111)]
    assert tuple(rows[k]["name"] for k in codes) == TABS
    assert all(not rows[k]["im_bild"] for k in codes)
    assert all(not rows[k]["bedienbar"] and rows[k]["grund"] == "abgeschnitten" for k in codes)
    assert await page.evaluate(
        """codes => codes.every(k => !__kiraBridge.target(k).frei
        && !__kiraBridge.drawn().some(d => d.code === k)
        && !__kiraBridge.surface().find(d => d.kennung === k).frei)""",
        codes,
    )
    default = await read(page)
    assert not set(default).intersection(codes)
    assert default["K44091"]["bedienbar"]
    await page.evaluate("document.getElementById('rail').scrollLeft = 140")
    await page.wait_for_function(
        """() => __kiraBridge.drawn().some(d => d.code === 'K44106')
        && !__kiraBridge.drawn().some(d => d.code === 'K44105')""",
        timeout=1500,
    )
    assert (await read(page))["K44106"]["bedienbar"]
    assert await page.evaluate("() => __kiraBridge.target('K44106').frei")


@pytest.mark.parametrize(
    ("position", "containing_block"),
    [("fixed", "transform:translateZ(0)"), ("absolute", "position:relative")],
)
async def test_positioned_control_clips_only_from_its_containing_block(
    page, position, containing_block
):
    await install(
        page,
        f"""
        <style>
        body {{margin:0}}
        #outer {{overflow:hidden; width:600px; height:600px}}
        #clip {{overflow:hidden; width:100px; height:100px}}
        button {{position:{position}; left:300px; top:300px; width:80px; height:32px}}
        </style>
        <div id="outer"><div id="clip"><button>Test</button></div></div>
        """,
    )

    async def check(visible, partial=False):
        state = await page.evaluate("""() => {
            const button = document.querySelector('button')
            const r = button.getBoundingClientRect()
            const hit = document.elementFromPoint(r.left + r.width/2, r.top + r.height/2)
            const [item] = __kiraBridge.look().elemente
            const t = __kiraBridge.target(item.kennung)
            return {native: hit === button, item, free: t.frei,
                point: t.frei && document.elementFromPoint(t.x, t.y) === button,
                mask: __kiraBridge.surface()[0].frei,
                drawn: __kiraBridge.drawn().some(d => d.code === item.kennung)}
        }""")
        assert state["native"] == (visible and not partial)
        assert state["item"]["im_bild"] == state["item"]["bedienbar"] == visible
        assert state["drawn"] == state["point"] == state["free"] == visible
        assert state["mask"] == (visible and not partial)
        if not visible:
            assert state["item"]["grund"] == "abgeschnitten"

    # Neither static wrapper clips a control positioned against the viewport.
    await check(True)
    if position == "fixed":
        await page.evaluate("clip.style.position = 'relative'")
        await check(True)
    # The same control can acquire a different containing block during layout.
    await page.evaluate("css => clip.style.cssText = css", containing_block)
    await check(False)
    await page.evaluate("document.querySelector('button').style.cssText = 'left:85px;top:10px'")
    await check(True, partial=True)
    await page.evaluate(
        """css => {
        document.querySelector('button').style.cssText = ''
        clip.style.cssText = ''
        outer.style.cssText = css
    }""",
        containing_block,
    )
    await check(True)
    await page.evaluate("outer.style.width = '200px'")
    await check(False)


async def test_fixed_wrapper_still_inherits_guards_above_its_containing_block(page):
    await install(
        page,
        """
        <div id="clip" style="overflow:hidden;width:20px;height:20px">
          <div style="position:fixed;left:300px;top:300px"><button>Test</button></div>
        </div>
        """,
    )
    assert (await read(page))["K44091"]["bedienbar"]
    await page.evaluate("clip.setAttribute('aria-disabled', 'true')")
    assert (await read(page, "K44091"))["K44091"]["grund"] == "deaktiviert"
    await page.evaluate("clip.style.opacity = '0'")
    assert (await read(page, "K44091"))["K44091"]["grund"] == "transparent"


async def test_nested_clips_shadow_controls_labels_and_obstructions(page):
    await install(
        page,
        """
        <div style="opacity:0"><button>Alpha</button></div>
        <button style="pointer-events:none">Pointer</button>
        <fieldset disabled><button>Fieldset</button></fieldset>
        <div inert><button>Inert</button></div>
        <div aria-disabled=true><button>Aria</button></div>
        <div style="height:5px;overflow:clip">
          <div style="padding-top:10px"><button>Vertikal</button></div>
        </div>
        <div style="position:relative">
          <button>Dialog</button><div style="position:absolute;inset:0"></div>
        </div>
        <label><input id="check" type="checkbox" style="opacity:0;width:1px">Wahl</label>
        <input type=file hidden aria-label="Foto">
        <div inert><input type=checkbox id="option" style="opacity:0"></div>
        <label for="option">Extern</label>
        <input style="opacity:0" aria-label="Unsichtbar" value="hidden-sentinel">
        <div style="opacity:0"><input aria-label="Kind" value="ancestor-sentinel"></div>
        <input autocomplete="one-time-code" aria-label="Code" value="secret-sentinel">
        <div id="shadow"></div>
        <script>
        document.querySelector('#shadow').attachShadow({mode:'open'}).innerHTML =
          '<button><span>Shadow</span></button>'
        </script>
    """,
    )
    rows = {r["name"]: r for r in (await read(page, "4")).values()}
    for name, why in {
        "Alpha": "transparent",
        "Pointer": "kein_zeiger",
        "Fieldset": "deaktiviert",
        "Inert": "deaktiviert",
        "Extern": "deaktiviert",
        "Code": "geschuetzt",
        "Aria": "deaktiviert",
        "Vertikal": "abgeschnitten",
        "Dialog": "verdeckt",
        "Foto": "dateifeld",
    }.items():
        assert not rows[name]["bedienbar"] and rows[name]["grund"] == why
    assert rows["Dialog"]["verdeckt"] and rows["Dialog"]["im_bild"]
    assert "sentinel" not in repr(rows) and rows["Code"]["geheim"]
    assert rows["Wahl"]["bedienbar"] and rows["Shadow"]["bedienbar"]
    drawn = await page.evaluate("() => __kiraBridge.drawn().map(d => d.code)")
    assert set(drawn) == {rows[k]["kennung"] for k in ("Wahl", "Shadow")}


async def test_partial_scaled_clip_has_own_point_but_no_mask_centre(page):
    await install(page, RAIL)
    await page.evaluate("""() => {
        const rail = document.getElementById('rail')
        rail.style.transformOrigin = '0 0'
        rail.style.transform = 'scale(1.5)'
        rail.scrollLeft = 28
    }""")
    entry = (await read(page))["K44106"]
    assert entry["teilweise"] and entry["bedienbar"]
    assert await page.evaluate("""() => {
        const t = __kiraBridge.target('K44106')
        const raw = __kiraBridge.surface().find(e => e.kennung === 'K44106')
        return t.frei && !raw.frei && document.elementFromPoint(t.x,t.y) === t.e
            && document.elementFromPoint(t.raw.x+t.raw.width/2,t.y) !== t.e
    }""")


async def test_offscreen_scroll_rechecks_the_same_node_before_press(page):
    from kirabridge.browser.session import Browser
    from kirabridge.browser.store import Refused

    await install(page, '<div style="height:1000px"></div><button>A</button>')
    el = await page.query_selector("button")
    await page.evaluate("""() => {
        const el = document.querySelector('button')
        el.scrollIntoView = () => el.replaceWith(el.cloneNode(true))
        window.clicks = 0
        document.addEventListener('click', () => clicks++)
    }""")
    with pytest.raises(Refused):
        await Browser._target(el)
    assert await page.evaluate("clicks === 0")
    replacement = await page.query_selector("button")
    target = await Browser._target(replacement)
    assert await target.evaluate("t => t.frei && t.e === document.elementFromPoint(t.x, t.y)")


async def test_extension_refuses_clipped_and_interrupted_clicks(page):
    source = Path(__file__).parents[1] / "src/kirabridge/browser/chrome/extension/content.js"
    await page.set_content(RAIL)
    await page.evaluate("""() => {
        window.chrome ??= {}
        window.chrome.runtime = {id:'fixture', onMessage:{addListener: f => {
            window.send = (fn,...args) => new Promise(ok => f({fn,args},{id:'fixture'},ok))
        }}}
        window.clicks = 0
        document.addEventListener('click', () => clicks++)
    }""")
    await page.evaluate("void (window.__kiraSheet = " + overlay_source() + ")")
    await page.evaluate(source.read_text("utf-8"))
    await page.evaluate("send('start',{show:true,start:44091})")
    assert (await page.evaluate("send('click','K44106')"))["fehler"] == "nicht_klickbar"
    assert await page.evaluate("clicks === 0 && document.getElementById('rail').scrollLeft === 0")
    assert (await page.evaluate("send('click','K44091')"))["wert"]
    assert await page.evaluate("clicks === 1")
    await page.evaluate("""() => {
        const el = __kiraBridge.find('K44091')
        el.onpointerdown = () => el.replaceWith(el.cloneNode(true))
    }""")
    assert (await page.evaluate("send('click','K44091')"))["fehler"] == "unbestaetigt"
    assert await page.evaluate("clicks === 1")
    link = await page.evaluate("""() => {
        const el = document.createElement('a')
        el.textContent = 'Ziel'
        el.href = '#original'
        el.onpointerdown = () => { el.href = '#changed' }
        document.body.append(el)
        return __kiraBridge.look().elemente.find(e => e.name === 'Ziel').kennung
    }""")
    assert (await page.evaluate("k => send('click', k)", link))["fehler"] == "unbestaetigt"
    assert await page.evaluate("clicks === 1 && !location.hash")
    await page.evaluate("""() => {
        const host = document.createElement('div')
        document.body.append(host)
        host.attachShadow({mode:'open'}).innerHTML =
            '<input autocomplete="section-a cc-number" value="private-sentinel">'
    }""")
    assert (await page.evaluate("send('look')")) == {"pausiert": True}


@pytest.mark.parametrize("failure", ["click", "settle"])
async def test_dialog_release_cleared_on_interruption(failure):
    browser = SimpleNamespace(click=AsyncMock(), settle=AsyncMock(), accept_dialog=False)
    getattr(browser, failure).side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError, match="interrupted"):
        await approved_click(browser, "K1")
    assert not browser.accept_dialog
    browser.click.assert_awaited_once_with("K1")
