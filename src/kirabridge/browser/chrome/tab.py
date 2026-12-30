"""The same browser the cards know, but it is the person's own Chrome behind the extension.

Nothing here can read a tab whose switch is off: the extension refuses, not this side."""

import asyncio
import base64
import contextlib
import itertools
import json
import sys
import time
from pathlib import Path

from ..release import STYLE
from ..session import Browser
from ..store import Refused
from ..surface import settled

PIECE = 700_000  # Chrome takes at most 1 MB per message
ANSWER = 40.0
QUIET = 0.9  # after a click that sends something the page may still be busy
SHORT = 0.3  # after any other step


class Link:
    """Questions to the extension and their answers, over whatever carries the messages."""

    def __init__(self, write):
        self.write, self.waiting, self.numbers = write, {}, itertools.count(1)

    async def ask(self, op: str, seconds: float = ANSWER, **args):
        number = next(self.numbers)
        text = json.dumps({"id": number, "op": op, "args": args})
        self.waiting[number] = future = asyncio.get_running_loop().create_future()
        try:
            if len(text) <= PIECE:
                self.write(text)
            else:
                parts = [text[i : i + PIECE] for i in range(0, len(text), PIECE)]
                for i, part in enumerate(parts):
                    self.write(
                        json.dumps({"id": number, "teil": i, "von": len(parts), "text": part})
                    )
            reply = await asyncio.wait_for(future, seconds)
        except TimeoutError:
            raise Refused(
                "chrome_antwortet_nicht",
                "Chrome antwortet nicht. Vielleicht wartet auf der Seite eine Rückfrage auf dich.",
            ) from None
        finally:
            self.waiting.pop(number, None)
        if "fehler" in reply:
            raise Refused(reply["fehler"], reply.get("hinweis", ""))
        return reply.get("wert")

    def answered(self, message: dict) -> bool:
        future = self.waiting.get(message.get("id"))
        if future and not future.done():
            future.set_result(message)
        return "id" in message


class Tab:
    def __init__(self, link: Link, about: dict, number: int):
        self.link, self.id, self.number, self.gone = link, about["id"], number, False
        self.closed = 0.0
        self.known: dict = {}  # codes of this tab only: the same page may be open in another
        self.update(about)

    def update(self, about: dict) -> None:
        self.url, self.name = about["url"], about["titel"]
        self.on = about["zustand"] in ("an", "arbeitet")
        self.state, self.front, self.last = about["zustand"], about["aktiv"], about["zuletzt"]
        self.since, self.opener = about.get("seit", 0), about.get("oeffner")

    def lost_at(self) -> float:
        """When work here became impossible; never, if that is not known."""
        if self.gone:
            return self.closed or float("inf")
        return self.since if self.state == "aus" else float("inf")

    @property
    def mark(self) -> str:
        """Ends every code of this tab, so that no code fits in two tabs."""
        text, n = "", self.number - 1
        while n:
            n, rest = divmod(n - 1, 26)
            text = chr(97 + rest) + text
        return text

    async def title(self) -> str:
        return self.name

    async def bring_to_front(self) -> None:
        await self.link.ask("zeigen", tab=self.id)


class OwnPage:
    def __init__(self, link: Link, key: str):
        self.link, self.key = link, key

    async def close(self) -> None:
        await self.link.ask("eigene_seite_zu", id=self.key)


class ChromeTab(Browser):
    where = "chrome"

    def __init__(self, folder: Path, profile, link: Link):
        super().__init__(folder, profile)
        self.link, self.context = link, True
        self.tabs: dict[int, Tab] = {}  # those showing the site
        self.met: dict[int, Tab] = {}  # every tab seen so far: a number is never given twice
        self.used = 0.0  # when the tab in use was last fit to work in, or was chosen
        self.questions: dict[str, tuple] = {}
        self.clicked, self.quiet = 0.0, 0.0
        self.count = itertools.count(1)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)

    # ---- tabs ----
    async def start(self) -> None:
        await self.prepare()

    async def stop(self) -> None:
        """Chrome belongs to the person; it is never closed from here."""

    async def prepare(self) -> None:
        """Work stays in its tab. When that one is closed, off or elsewhere, no other tab takes its
        place by itself: only one the person switched on after that, or one that is chosen."""
        await self.refresh()
        tab = self.active
        if tab and tab.on and not tab.gone:
            self.used = time.time() * 1000
            return
        ready = self.others()
        fresh = [t for t in ready if tab and t.since > max(self.used, tab.lost_at())]
        if tab is None:
            # The tab the person switched on; among several the one looked at last.
            if found := max(ready or self.tabs.values(), key=lambda t: t.last, default=None):
                self.choose(found)
        elif fresh:
            self.choose(max(fresh, key=lambda t: t.since))
        elif not ready and (tab.gone or tab.state == "aus"):
            # All are off, so nothing can happen in a wrong one; this only says which is meant.
            self.active = None
            if self.tabs:
                self.choose(max(self.tabs.values(), key=lambda t: t.last))

    async def refresh(self) -> None:
        seen = {a["id"]: a for a in await self.link.ask("tabs")}
        for key, about in seen.items():
            if key in self.met:
                self.met[key].update(about)
            else:
                self.met[key] = Tab(self.link, about, len(self.met) + 1)
        self.tabs = {k: self.met[k] for k, a in seen.items() if a["url"]}
        if self.active:
            # Closed, or off and gone to a page this extension does not name.
            self.active.gone = self.active.id not in seen

    def choose(self, page) -> None:
        self.active, self.used = page, time.time() * 1000
        page.gone = False

    def others(self) -> list:
        return [t for t in self.tabs.values() if t.on and t is not self.active]

    def number(self, page) -> int:
        return page.number

    def pages(self) -> list:
        return sorted(self.tabs.values(), key=lambda t: t.number)

    def lost(self) -> Refused:
        ready = [{"reiter": t.number, "seite": t.name} for t in self.others()]
        return Refused(
            "reiter_weg",
            f"Reiter {self.active.number}, in dem gearbeitet wurde, ist zu oder zeigt eine andere "
            "Seite. Nichts getan. Mit browser.reiter einen anderen wählen.",
            eingeschaltet=ready,
        )

    def page(self):
        if self.active is None:
            raise Refused(
                "kein_tab",
                "In Chrome ist keine unterstützte Seite offen. browser.oeffnen öffnet sie.",
            )
        self.touched = True
        if self.active.gone:
            raise self.lost()
        return self.active

    def tell(self) -> dict:
        """In which tab a card worked, and whether the person now looks at another one."""
        if not self.active or not self.touched:
            return {}
        told = {"im_reiter": self.active.number}
        front = [t for t in self.others() if t.front and t.last > self.active.last]
        if front:
            told["mensch_sieht_reiter"] = max(front, key=lambda t: t.last).number
        return told

    async def beside(self, before: set) -> list:
        """Tabs the page opened by itself since ``before``. They are off until switched on."""
        await self.refresh()
        return [
            {"reiter": t.number, "seite": t.name, "schablone": t.state}
            for t in self.pages()
            if t.number not in before and self.active and t.opener == self.active.id
        ]

    async def hold(self, page) -> None:
        await self.refresh()
        if page and (page.gone or page.id not in self.tabs or not page.on):
            raise Refused(
                "reiter_weg",
                f"Reiter {page.number}, für den die Freigabe galt, ist zu, ausgeschaltet oder "
                "zeigt eine andere Seite. Nichts getan.",
            )
        self.active = page

    async def load(self, tab: Tab, url: str) -> None:
        start, self.next = self.next, self.next + 200
        self._remember()
        await self.link.ask(
            "laden",
            tab=tab.id,
            optionen={
                "start": start,
                "known": dict(list(tab.known.items())[-600:]),
                "suffix": tab.mark,
                "show": self.show,
                "hide": self.profile.hidden(url),
            },
        )

    async def call(self, name: str, *args):
        tab = self.page()
        for attempt in range(24):
            try:
                return await self.link.ask("seite", tab=tab.id, fn=name, args=list(args))
            except Refused as exc:
                if exc.code == "schablone_aus":
                    raise Refused(
                        "schablone_aus",
                        "Die Schablone ist in diesem Tab aus. Der Mensch schaltet sie in Chrome "
                        "ein, oder auf seinen Wunsch schablone.schalten an=true.",
                        reiter=tab.number,
                        eingeschaltet=[
                            {"reiter": t.number, "seite": t.name} for t in self.others()
                        ],
                    ) from None
                if exc.code == "tab_weg":
                    tab.gone = True
                    if tab is self.active:
                        raise self.lost() from None
                if exc.code != "nicht_geladen" or attempt == 23:
                    raise
            await self.load(tab, tab.url)
            await asyncio.sleep(0.1)

    # ---- reading ----
    async def look(self) -> dict:
        tab = self.page()
        view = await self.call("look")
        self.next = max(self.next, view["next"])
        tab.known.update(view["known"])
        tab.url, tab.name = view["url"], view["titel"]
        return {
            k: view[k]
            for k in ("url", "titel", "elemente", "meldungen", "ausgelassen", "bereit", "geburt")
        }

    async def settle(self) -> dict:
        last, end = None, time.monotonic() + 6
        while True:
            view = await self.look()
            now = json.dumps([view["url"], view["elemente"], view["meldungen"]])
            still = view["bereit"] and time.monotonic() - self.clicked > self.quiet
            if (now == last and still) or time.monotonic() > end:
                return view
            last = now
            await asyncio.sleep(0.15)

    async def rows(self) -> list:
        return await self.call("rows")

    async def text(self) -> str:
        return await self.call("text")

    async def note(self, **values) -> dict:
        return await self.call("note", values)

    async def pictures(self) -> dict:
        return await self.call("pictures")

    async def surface(self) -> list[dict]:
        return await self.call("surface")

    async def geometry(self) -> dict:
        end = time.monotonic() + 2
        while True:
            view = {**await self.call("geometry"), **await self.frame()}
            if not self.native:
                if sys.platform == "win32":
                    view["nativ"] = None
                return view
            scale = view["dpr"] / (view.get("zoom") or 1)
            title = view.get("titel") or self.page().name
            view["nativ"] = await self.of_system("place", title, view.get("fenster"), scale)
            if settled(view) or time.monotonic() > end:
                return view
            await asyncio.sleep(0.2)  # a bar above the page is just coming or going

    # ---- windows ----
    async def frame(self) -> dict:
        return await self.link.ask("fenster", tab=self.page().id)

    async def bring(self, page) -> dict | None:
        """Chrome shows the tab; on Windows the system then says whether it is really in front."""
        shown = await self.link.ask("zeigen", tab=page.id)
        title = shown["titel"] if isinstance(shown, dict) else page.name
        return await self.of_system("lift", title)

    async def window(self, action: str, place: dict) -> dict:
        tab, states = self.page(), {"minimized": "minimiert", "maximized": "maximiert"}
        await self.frame()  # a tab that is off is not moved either
        shown = await self.bring(tab) if action == "vorn" else None
        if place or action not in ("vorn", "stand"):
            wanted = {v: k for k, v in states.items()}.get(action, "normal")
            await self.link.ask("fenster_setzen", tab=tab.id, zustand=wanted, lage=place)
        last, end = None, time.monotonic() + 4
        while True:
            now = await self.frame()
            if now == last or time.monotonic() > end:
                break
            last = now
            await asyncio.sleep(0.25)
        front = shown["fokus"] if shown else now["im_vordergrund"]
        return {
            "zustand": states.get(now["zustand"], now["zustand"]),
            "fenster": now["fenster"],
            "vorn": front,
            **({"sichtbar": shown["sichtbar"]} if shown else {}),
            "einheit": "Punkte von Chrome",
        }

    async def element(self, code: str):
        code = code.strip()
        if about := await self.call("about", code):
            return code, about
        raise Refused(
            "kennung_weg",
            f"{code} gibt es auf dieser Seite nicht mehr. Mit browser.sehen neu nachsehen.",
        )

    # ---- acting ----
    async def _act(self, name: str, *args) -> None:
        for _ in range(8):  # the person's hand goes first
            try:
                await self.call(name, *args)
                self.clicked, self.quiet = time.monotonic(), SHORT
                return
            except Refused as exc:
                if exc.code != "mensch_bedient":
                    raise
                last = exc
            await asyncio.sleep(0.5)
        raise last

    async def _press(self, element) -> None:
        await self._act("click", element)

    async def click(self, code: str) -> dict:
        about = await super().click(code)
        if self.profile.needs_release(about):
            self.quiet = QUIET
        return about

    async def _type(self, element, value: str) -> None:
        await self._act("fill", element, value)

    async def _choose(self, element, label: str) -> None:
        await self._act("choose", element, label)

    async def upload(self, code: str, files: list[Path]) -> None:
        await self._act(
            "files",
            code,
            [
                {"name": f"foto{i}.jpg", "data": base64.b64encode(p.read_bytes()).decode()}
                for i, p in enumerate(files, 1)
            ],
        )

    async def go(self, url: str, discard: bool = False) -> None:
        """``discard`` leaves without Chrome asking, for what is ours or may be thrown away."""
        if not self.allowed(url):
            raise Refused("fremde_seite", "Diese Adresse gehört nicht zum Profil.")
        await self.prepare()
        at = self.active
        self.touched = True
        if at and (at.gone or not at.url):
            # The person is on another site there: that tab is left alone, and so are the others.
            if self.others():
                raise self.lost()
            at = None
        # A tab that is off is not moved either; this look says so.
        before = (await self.call("look"))["geburt"] if at else None
        if discard and at:
            await self.call("leave")
        tab = await self.link.ask("gehe", tab=at.id if at else None, url=url)
        for _ in range(250):  # until the tab shows the new page, not still the old one
            await asyncio.sleep(0.1)
            await self.refresh()
            if at is None:
                if tab in self.tabs:
                    at = self.tabs[tab]
                    self.choose(at)
                continue
            if at.gone:
                raise self.lost()
            try:
                if (await self.call("look"))["geburt"] != before:
                    break
            except Refused as exc:
                if exc.code != "unklar":
                    raise
        else:
            raise Refused(
                "seite_laedt_nicht",
                "Die Seite lädt nicht. Vielleicht fragt Chrome, ob sie verlassen werden soll: "
                "Das entscheidet der Mensch, oder verwerfen=true auf seinen Wunsch.",
            )
        await self.settle()

    async def shrink(self, script: str, data: str, kind: str) -> str:
        return await self.link.ask("foto", data=data, art=kind)

    # ---- pages of our own ----
    async def _own(self, page: dict) -> str:
        key = f"p{int(time.time())}-{next(self.count)}"
        await self.link.ask(
            "eigene_seite",
            id=key,
            inhalt={
                "titel": page["title"],
                "koerper": page["body"],
                "knopf": page.get("button", ""),
                "notiz": page.get("note", ""),
                "stil": STYLE,
            },
        )
        self.shown = await self.of_system("lift", f"KiraBridge: {page['title']}")
        return key

    async def show_page(self, page: dict, picture: Path) -> str:
        await self._own(page)
        return ""

    async def ask_page(self, page: dict, decided, closed):
        key = await self._own(page)
        self.questions[key] = (decided, closed)
        return OwnPage(self.link, key)

    async def set_overlay(self, show: bool) -> None:
        self.show = show
        await self.call(
            "configure",
            {
                "start": self.next,
                "known": {},
                "show": show,
                "hide": self.profile.hidden(self.page().url),
            },
        )

    async def switch(self, on: bool) -> None:
        tab = self.page()
        await self.link.ask("schalten", tab=tab.id, an=on)
        await self.refresh()
        self.choose(tab)

    async def event(self, message: dict) -> None:
        kind = message.get("ereignis")
        if kind == "bereit":
            with contextlib.suppress(Refused):
                if message["tab"] not in self.met:
                    await self.refresh()
                if tab := self.met.get(message["tab"]):
                    await self.load(tab, message["url"])
        elif kind == "tab_zu":
            if tab := self.met.get(message["tab"]):
                tab.closed = time.time() * 1000
        elif kind == "entscheidung" and message.get("seite") in self.questions:
            decided, _ = self.questions.pop(message["seite"])
            await decided(message.get("ja") is True)
        elif kind == "seite_zu" and message.get("seite") in self.questions:
            self.questions.pop(message["seite"])[1]()
