"""One visible Chromium with a profile of its own, driven through the codes of the overlay.

The person sees every step and can take over at any time. Passwords are never read or typed.
A page outside the profile's hosts can be visited by hand but is not read or operated.
"""

import asyncio
import contextlib
import json
import re
import sys
import time
from importlib import resources
from pathlib import Path
from urllib.parse import urlsplit

from .native import ACTIONS, FAILURES, native
from .store import Refused, fold

SETTLE = 4.0
# The page was replaced while it was being read; reading again is harmless.
NAVIGATED = re.compile(
    "context was destroyed|navigat|Cannot find context|detached|properties of undefined",
    re.IGNORECASE,
)


def overlay_source() -> str:
    return resources.files(__package__).joinpath("overlay.js").read_text("utf-8")


class Browser:
    where = "eigen"

    def __init__(self, folder: Path, profile, *, headless: bool = False):
        self.folder, self.profile, self.headless = folder, profile, headless
        self.playwright = self.context = self.active = None
        self.native = None if headless else native()
        self.own = set()  # control pages: never read, never operated by a card
        self.source = overlay_source()
        self.known: dict = {}
        self.numbers: dict = {}  # a tab keeps its number, and none is given twice
        self.touched = False
        self.shown: dict | None = None  # how the last release page came to the front
        self.show = True
        self.accept_dialog = self.discard = False
        self.dialogs: list[str] = []
        self.sending: dict = {}  # requests of the page that are still under way
        self.next = 1
        with contextlib.suppress(OSError, ValueError, KeyError):
            # Codes of an earlier run must not come back with another meaning.
            self.next = json.loads((folder / "kennungen.json").read_text("utf-8"))["next"]

    # ---- life ----
    async def start(self) -> None:
        if self.context:
            return
        try:
            from playwright.async_api import async_playwright
        except ImportError:
            raise Refused(
                "browser_fehlt",
                "Playwright fehlt: 'uv sync --extra browser', dann 'playwright install chromium'.",
            ) from None
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.playwright = await async_playwright().start()
        options = {"headless": self.headless, "locale": "de-DE", "accept_downloads": False}
        if self.headless:
            options["viewport"] = {"width": 1280, "height": 900}
        else:
            options["no_viewport"] = True
        # The bundled Chromium, else an installed Chrome.
        chromium = self.playwright.chromium
        if not Path(chromium.executable_path).exists():
            options["channel"] = "chrome"
        try:
            self.context = await chromium.launch_persistent_context(
                str(self.folder / "profil"), **options
            )
        except Exception as exc:
            await self.playwright.stop()
            self.playwright = None
            raise Refused(
                "browser_startet_nicht", str(exc).splitlines()[0][:300], plattform=sys.platform
            ) from None
        self.context.set_default_timeout(8000)
        self.context.on("page", self._opened)
        self.context.on("close", lambda *_: self._closed())
        for page in self.context.pages:
            self._opened(page)

    def _closed(self) -> None:
        self.context = self.active = None

    async def stop(self) -> None:
        if self.context:
            with contextlib.suppress(Exception):
                await self.context.close()
        if self.playwright:
            await self.playwright.stop()
        self.context = self.playwright = self.active = None

    def _opened(self, page) -> None:
        self.active = page
        page.on("dialog", self._dialog)
        page.on("domcontentloaded", self._loaded)
        page.on("close", self._gone)
        page.on("request", self._sent)
        page.on("requestfinished", lambda request: self.sending.pop(request, None))
        page.on("requestfailed", lambda request: self.sending.pop(request, None))

    def _sent(self, request) -> None:
        if request.resource_type in ("fetch", "xhr", "document"):
            self.sending[request] = time.monotonic()

    def busy(self) -> bool:
        """Whether the page is still sending: going on now could cut off what a click began.
        A connection held open for seconds is a news channel, not an answer awaited."""
        old = time.monotonic() - 3
        self.sending = {r: t for r, t in self.sending.items() if t > old}
        return bool(self.sending)

    def _gone(self, page) -> None:
        self.own.discard(page)
        if page is self.active:
            rest = [p for p in self.pages() if p is not page]
            self.active = rest[-1] if rest else None

    async def _dialog(self, dialog) -> None:
        if dialog.type == "beforeunload":  # "Leave site?": only what may be thrown away
            await (dialog.accept() if self.discard else dialog.dismiss())
            return
        self.dialogs.append(dialog.message[:300])
        accept, self.accept_dialog = self.accept_dialog, False
        await (dialog.accept() if accept else dialog.dismiss())

    async def _loaded(self, page) -> None:
        with contextlib.suppress(Exception):
            await self.install(page)

    def number(self, page) -> int:
        return self.numbers.setdefault(page, len(self.numbers) + 1)

    def choose(self, page) -> None:
        self.active = page

    def tell(self) -> dict:
        return {}

    # ---- windows ----
    async def of_system(self, name: str, *args):
        """One question to Windows about the windows of this browser; None if it does not say."""
        if not self.native:
            return None
        try:
            return await asyncio.to_thread(getattr(self.native, name), *args)
        except FAILURES:
            return None

    async def bring(self, page) -> dict | None:
        """The tab and its window to the front; on Windows also what truly came of it."""
        await page.bring_to_front()
        return await self.of_system("lift", await page.title())

    async def window(self, action: str, place: dict) -> dict:
        if not self.native:
            raise Refused("nur_chrome", "Hier bewegt nur der Mensch dieses Fenster.")
        page = self.page()
        if action == "vorn":
            await self.bring(page)
        what = action if action in ACTIONS else ""
        after = await self.of_system("set", await page.title(), what, place)
        if not after:
            raise Refused("fenster_unklar", "Windows nennt kein Fenster zu dieser Seite.")
        return {**after, "einheit": "Bildschirmpixel"}

    async def beside(self, before: set) -> list:
        return []

    async def hold(self, page) -> None:
        """Before a released action: back to the tab it was asked for."""

    def pages(self) -> list:
        return [p for p in (self.context.pages if self.context else []) if p not in self.own]

    async def new_page(self, *, own: bool = False):
        before = self.active
        page = await self.context.new_page()
        if own:
            self.own.add(page)
            self.active = before
        return page

    def page(self):
        if not self.context or not self.active:
            raise Refused("browser_zu", "Der Browser ist nicht offen. Zuerst browser.oeffnen.")
        return self.active

    # ---- overlay ----
    def allowed(self, url: str) -> bool:
        return self.profile.allows(url)

    async def install(self, page) -> None:
        if page in self.own:
            return
        for number, frame in enumerate(page.frames):
            if not self.allowed(frame.url):
                continue
            start, self.next = self.next, self.next + (200 if number == 0 else 0)
            options = {
                "start": start,
                "known": self.known if number == 0 else {},
                "show": self.show,
                "suffix": "" if number == 0 else chr(96 + min(number, 26)),
                "hide": self.profile.hidden(page.url),
            }
            with contextlib.suppress(Exception):
                if not await frame.evaluate("() => !!window.__kiraBridge"):
                    await frame.evaluate(self.source, options)
        self._remember()

    def _remember(self) -> None:
        with contextlib.suppress(OSError):
            (self.folder / "kennungen.json").write_text(json.dumps({"next": self.next}), "utf-8")

    async def _each(self, script: str, argument=None) -> list:
        """[(frame, answer)] of every frame the profile covers, installing where missing."""
        page = self.page()
        if not self.allowed(page.url):
            raise Refused(
                "fremde_seite",
                "Diese Seite gehört nicht zum Profil. Sie wird weder gelesen noch bedient.",
                seite=urlsplit(page.url).hostname or page.url[:60],
            )
        for attempt in range(10):
            try:
                if not await page.evaluate("() => !!window.__kiraBridge"):
                    await self.install(page)
                found = []
                for frame in page.frames:
                    if frame is page.main_frame:
                        found.append((frame, await frame.evaluate(script, argument)))
                    elif self.allowed(frame.url):
                        with contextlib.suppress(Exception):
                            if await frame.evaluate("() => !!window.__kiraBridge"):
                                found.append((frame, await frame.evaluate(script, argument)))
                return found
            except Exception as exc:
                if attempt == 9 or not NAVIGATED.search(str(exc)):
                    raise
                await asyncio.sleep(0.25)
        return []

    async def look(self) -> dict:
        seen = await self._each("() => window.__kiraBridge.look()")
        main = seen[0][1]
        self.next = max(self.next, main["next"])
        self.known.update(main["known"])
        result = {k: main[k] for k in ("url", "titel", "elemente", "meldungen", "ausgelassen")}
        for _, more in seen[1:]:
            result["elemente"] += more["elemente"]
            result["meldungen"] += more["meldungen"]
        if self.dialogs:
            result["meldungen"] += self.dialogs
            self.dialogs = []
        return result

    async def rows(self) -> list:
        return [r for _, rows in await self._each("() => window.__kiraBridge.rows()") for r in rows]

    async def text(self) -> str:
        return (await self._each("() => window.__kiraBridge.text()"))[0][1]

    async def note(self, **values) -> dict:
        return (await self._each("v => window.__kiraBridge.note(v)", values))[0][1]

    async def pictures(self) -> dict:
        return (await self._each("() => window.__kiraBridge.pictures()"))[0][1]

    async def upload(self, code: str, files: list[Path]) -> None:
        element, _ = await self.element(code)
        await element.set_input_files([str(p) for p in files])

    async def shrink(self, script: str, data: str, kind: str) -> str:
        page = await self.new_page(own=True)
        try:
            return await page.evaluate(script, [data, kind])
        finally:
            await page.close()

    async def show_page(self, page: dict, picture: Path) -> str:
        """A page of our own beside the site; returns where its picture lies."""
        from .release import page_html

        shown = await self.new_page(own=True)
        await shown.set_content(page_html(**page))
        await self.bring(shown)
        await shown.screenshot(path=str(picture), full_page=True)
        return str(picture)

    async def ask_page(self, page: dict, decided, closed):
        """A page with the person's two buttons; ``decided(yes)`` follows a real click only."""
        from .release import page_html

        shown = await self.new_page(own=True)
        await shown.expose_function("kiraBridgeEntscheidung", decided)
        await shown.set_content(page_html(**page))
        shown.on("close", lambda *_: closed())
        self.shown = await self.bring(shown)
        return shown

    async def surface(self) -> list[dict]:
        return [
            r for _, rows in await self._each("() => window.__kiraBridge.surface()") for r in rows
        ]

    async def geometry(self) -> dict:
        view = (await self._each("() => window.__kiraBridge.geometry()"))[0][1]
        if self.native:
            title = await self.page().title()
            view["nativ"] = await self.of_system("place", title, None, view["dpr"])
        elif sys.platform == "win32":
            # A missing Windows reader must never turn CSS coordinates into macOS points.
            view["nativ"] = None
        return view

    async def prepare(self) -> None:
        """Before every card."""

    async def set_overlay(self, show: bool) -> None:
        self.show = show
        for page in self.pages():
            for frame in page.frames:
                with contextlib.suppress(Exception):
                    await frame.evaluate(
                        "o => window.__kiraBridge && window.__kiraBridge.configure(o)",
                        {
                            "start": self.next,
                            "known": {},
                            "show": show,
                            "hide": self.profile.hidden(page.url),
                        },
                    )

    async def element(self, code: str):
        """(handle, description) of exactly the control that carries this code."""
        code = code.strip()
        for frame, about in await self._each("c => window.__kiraBridge.about(c)", code):
            if about:
                handle = await frame.evaluate_handle("c => window.__kiraBridge.find(c)", code)
                if element := handle.as_element():
                    with contextlib.suppress(Exception):
                        await frame.evaluate("c => window.__kiraBridge.mark(c)", code)
                    return element, about
        raise Refused(
            "kennung_weg",
            f"{code} gibt es auf dieser Seite nicht mehr. Mit browser.sehen neu nachsehen.",
        )

    # ---- acting ----
    async def go(self, url: str, discard: bool = False) -> None:
        if not self.allowed(url):
            raise Refused("fremde_seite", "Diese Adresse gehört nicht zum Profil.")
        await self.start()
        page = self.active or await self.new_page()
        self.discard = discard
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        except Exception as exc:
            said = str(exc).splitlines()[0][:200]
            if "ERR_ABORTED" in said:
                said = "Auf der Seite steht Ungesichertes. verwerfen=true gibt es auf."
            raise Refused("seite_laedt_nicht", said) from None
        finally:
            self.discard = False
        self.active = page
        await self.settle()

    async def settle(self) -> dict:
        """Look until two looks agree, so that the answer describes the finished page."""
        last, end = None, asyncio.get_running_loop().time() + SETTLE
        while True:
            with contextlib.suppress(Exception):
                await self.page().wait_for_load_state("domcontentloaded", timeout=5000)
            view = await self.look()
            now = json.dumps([view["url"], view["elemente"], view["meldungen"]])
            if (now == last and not self.busy()) or asyncio.get_running_loop().time() > end:
                return view
            last = now
            await asyncio.sleep(0.15)

    async def click(self, code: str) -> dict:
        element, about = await self.element(code)
        if about.get("gesperrt"):
            raise Refused("gesperrt", f"{about['name']} ist auf der Seite gerade gesperrt.")
        await self._press(element)
        return about

    @staticmethod
    async def _target(element):
        """Resolve the same live control before input. Only scroll an off-viewport target."""
        target = await element.evaluate_handle("""e => {
            const sheet = window.__kiraBridge
            let t = sheet?.forElement(e)
            if (t?.grund === 'ausserhalb' && !t.gesperrt) {
                t.press.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'})
                const now = sheet.forElement(e)
                if (now?.press !== t.press || now.destination !== t.destination ||
                    now.form !== t.form) return null
                t = now
            }
            return t
        }""")
        if not await target.evaluate("t => !!t?.frei"):
            raise Refused(
                "nicht_klickbar", "Kein freier Treffer auf diesem Ziel. Mit browser.sehen prüfen."
            )
        return target

    async def _press(self, element) -> None:
        target = await self._target(element)
        press = (await target.get_property("press")).as_element()
        position = await target.evaluate("""t => {
            if (!t.partial) return null
            return {x: t.x - t.raw.left - t.press.clientLeft,
                    y: t.y - t.raw.top - t.press.clientTop}
        }""")
        # A failed click may already have reached the page. Never repeat via the label.
        await press.click(timeout=4000, position=position)

    async def _type(self, element, value: str) -> None:
        await self._target(element)
        await element.fill(value)
        await element.evaluate("e => e.blur()")

    async def _choose(self, element, label: str) -> None:
        await self._target(element)
        await element.select_option(label=label)

    async def fill(self, code: str, value: str) -> dict:
        """Types a value and reads it back. A page may format it: "1200" becomes "1.200"."""
        element, about = await self.element(code)
        if about.get("geheim"):
            raise Refused("geheim", "Passwörter gibt nur der Mensch selbst im Browser ein.")
        if about.get("gesperrt"):
            raise Refused("gesperrt", f"{about['name']} ist auf der Seite gerade gesperrt.")
        if about["art"] == "auswahl":
            return await self.select(element, about, value)
        if about["art"] != "feld":
            raise Refused("kein_feld", f"{code} ist kein Eingabefeld, sondern: {about['art']}.")
        limit = about.get("max_zeichen")
        if limit and len(value) > limit:
            raise Refused(
                "zu_lang", f"{about['name']} fasst {limit} Zeichen, das sind {len(value)}."
            )
        await self._type(element, value)
        await asyncio.sleep(0.05)
        after = (await self.element(code))[1].get("wert", "")
        if not same_value(value, after):
            raise Refused(
                "nicht_uebernommen", f"Die Seite zeigt etwas anderes in {code}.", jetzt=after[:200]
            )
        return {**about, "wert": after}

    async def select(self, element, about: dict, value: str) -> dict:
        if options := about.get("moeglich"):
            hits = [o for o in options if fold(o) == fold(value)] or [
                o for o in options if fold(value) in fold(o)
            ]
            if len(hits) != 1:
                raise Refused("auswahl_unklar", f"'{value}' passt nicht genau.", moeglich=options)
            await self._choose(element, hits[0])
        else:
            wanted = fold(value) not in ("nein", "aus", "false", "0")
            if bool(about.get("wert")) != wanted:
                await self._press(element)
        after = (await self.element(about["kennung"]))[1]
        return after


def same_value(wanted: str, shown: str) -> bool:
    wanted, shown = " ".join(wanted.split()), " ".join(str(shown).split())
    if wanted == shown:
        return True
    digits = re.sub(r"\D", "", wanted)
    plain = re.fullmatch(r"[\d.,\s€]+", wanted) and re.fullmatch(r"[\d.,\s€]+", shown)
    return bool(plain and digits) and digits == re.sub(r",00\b|\D", "", shown)
