"""The same browser the cards know, but it is the person's own Chrome behind the extension.

Nothing here can read a tab whose switch is off: the extension refuses, not this side."""

import asyncio
import base64
import contextlib
import itertools
import json
import time
from pathlib import Path

from ..release import STYLE
from ..session import Browser
from ..store import Refused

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
    def __init__(self, link: Link, about: dict):
        self.link, self.id = link, about["id"]
        self.update(about)

    def update(self, about: dict) -> None:
        self.url, self.name = about["url"], about["titel"]
        self.on = about["zustand"] in ("an", "arbeitet")
        self.state, self.front, self.last = about["zustand"], about["aktiv"], about["zuletzt"]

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
        self.tabs: dict[int, Tab] = {}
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
        seen = {a["id"]: a for a in await self.link.ask("tabs")}
        self.tabs = {k: self.tabs.get(k) or Tab(self.link, a) for k, a in seen.items() if a["url"]}
        for key, tab in self.tabs.items():
            tab.update(seen[key])
        if self.active is None or self.active.id not in self.tabs or not self.active.on:
            # The tab the person switched on; among several the one looked at last.
            ready = sorted(self.tabs.values(), key=lambda t: (t.on, t.last), reverse=True)
            self.active = ready[0] if ready else None

    def pages(self) -> list:
        return list(self.tabs.values())

    def page(self):
        if self.active is None:
            raise Refused(
                "kein_tab",
                "In Chrome ist keine unterstützte Seite offen. browser.oeffnen öffnet sie.",
            )
        return self.active

    async def load(self, tab: int, url: str) -> None:
        start, self.next = self.next, self.next + 200
        self._remember()
        await self.link.ask(
            "laden",
            tab=tab,
            optionen={
                "start": start,
                "known": dict(list(self.known.items())[-600:]),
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
                    ) from None
                if exc.code != "nicht_geladen" or attempt == 23:
                    raise
            await self.load(tab.id, tab.url)
            await asyncio.sleep(0.1)

    # ---- reading ----
    async def look(self) -> dict:
        view = await self.call("look")
        self.next = max(self.next, view["next"])
        self.known.update(view["known"])
        self.page().url, self.page().name = view["url"], view["titel"]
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
        page = await self.call("geometry")
        return {**page, **await self.link.ask("fenster", tab=self.page().id)}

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
        # A tab that is off is not moved either; this look says so.
        before = (await self.call("look"))["geburt"] if self.active else None
        if discard and self.active:
            await self.call("leave")
        tab = await self.link.ask("gehe", tab=self.active.id if self.active else None, url=url)
        for _ in range(250):  # until the tab shows the new page, not still the old one
            await asyncio.sleep(0.1)
            await self.prepare()
            if self.active is None or self.active.id != tab:
                if tab in self.tabs:
                    self.active = self.tabs[tab]
                continue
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
        await self.link.ask("schalten", tab=self.page().id, an=on)
        await self.prepare()

    async def event(self, message: dict) -> None:
        kind = message.get("ereignis")
        if kind == "bereit":
            with contextlib.suppress(Refused):
                await self.load(message["tab"], message["url"])
        elif kind == "entscheidung" and message.get("seite") in self.questions:
            decided, _ = self.questions.pop(message["seite"])
            await decided(message.get("ja") is True)
        elif kind == "seite_zu" and message.get("seite") in self.questions:
            self.questions.pop(message["seite"])[1]()
