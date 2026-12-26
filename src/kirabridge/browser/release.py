"""Nothing leaves the Mac without the person's own click.

A release is a page of the KiraBridge browser itself, beside the site. It shows exactly what
would happen. Its buttons are in no list of controls and no card can press them. One click
allows one action, once, for a few minutes, and only while nothing about it has changed.
"""

import asyncio
import contextlib
import html
import time

from .store import Refused

VALID = 15 * 60
STYLE = """body{font:16px/1.5 -apple-system,sans-serif;margin:0;background:#f4f4f2;color:#1c1c1a}
main{max-width:760px;margin:32px auto;background:#fff;border-radius:12px;padding:28px 32px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:26px;margin:18px 0 4px}
.p{font-size:22px;font-weight:700}
.t{white-space:pre-wrap;border-top:1px solid #ddd;padding-top:14px;margin-top:14px}
.f{display:flex;gap:8px;overflow:auto;margin:14px 0}.f img{height:190px;border-radius:8px}
dl{display:grid;grid-template-columns:auto 1fr;gap:2px 16px}dt{color:#666}dd{margin:0}
.w{background:#fff4d6;border-radius:8px;padding:10px 14px;margin:14px 0}
button{font:600 17px sans-serif;border:0;border-radius:9px;padding:13px 22px;
margin:20px 12px 0 0;cursor:pointer}
#knoepfe{position:sticky;bottom:0;background:#fff;padding-bottom:14px}
#ja{background:#166534;color:#fff}#nein{background:#e4e4e0}"""


def facts(title: str, text: str = "", **lines) -> str:
    """The body of a release page: what it is about, line by line, everything escaped."""
    rows = "".join(
        f"<dt>{html.escape(k)}</dt><dd>{html.escape(str(v))}</dd>" for k, v in lines.items()
    )
    shown = f'<div class="t">{html.escape(text)}</div>' if text else ""
    return f"<h2>{html.escape(title)}</h2><dl>{rows}</dl>{shown}"


def page_html(title: str, body: str, button: str = "", note: str = "") -> str:
    buttons = (
        f'<button id="ja">{html.escape(button)}</button><button id="nein">Nicht jetzt</button>'
        "<script>for(const b of document.querySelectorAll('button'))b.onclick=e=>{"
        "if(!e.isTrusted)return;for(const x of document.querySelectorAll('button'))x.disabled=true;"
        "kiraBridgeEntscheidung(b.id==='ja')}</script>"
        if button
        else ""
    )
    return (
        f"<!doctype html><html lang=de><meta charset=utf-8><title>KiraBridge: "
        f"{html.escape(title)}</title><style>{STYLE}</style><main><h1>{html.escape(title)}</h1>"
        f"<div>{html.escape(note)}</div>{body}{buttons}</main></html>"
    )


class Releases:
    def __init__(self, browser, lock: asyncio.Lock):
        self.browser, self.lock = browser, lock
        self.items: dict[str, dict] = {}
        self.count = 0
        self.running: set = set()

    async def ask(self, *, key: str, title: str, body: str, button: str, action) -> dict:
        """Shows the page, or reports what became of the same request. ``action`` runs once
        after the click and returns the reply."""
        for item in self.items.values():
            if item["key"] == key and item["state"] in ("wartet", "laeuft"):
                if time.monotonic() < item["until"] or item["state"] == "laeuft":
                    return self.state(item["id"])
                item["state"] = "abgelaufen"
        self.count += 1
        item = {
            "id": f"g{self.count}",
            "key": key,
            "title": title,
            "state": "wartet",
            "until": time.monotonic() + VALID,
            "result": None,
            "site": self.browser.active,
            "seen": None,
        }
        self.items[item["id"]] = item

        async def decided(yes: bool) -> None:
            task = asyncio.create_task(self._decided(item, yes, action))
            self.running.add(task)
            task.add_done_callback(self.running.discard)

        note = "Das geschieht erst mit deinem Klick."
        item["page"] = await self.browser.ask_page(
            {"title": title, "body": body, "button": button, "note": note},
            decided,
            lambda: self._shut(item),
        )
        item["seen"], self.browser.shown = self.browser.shown, None
        return self.state(item["id"])

    @staticmethod
    def _shut(item: dict) -> None:
        if item["state"] == "wartet":
            item["state"] = "abgelehnt"

    async def _decided(self, item: dict, yes: bool, action) -> None:
        if item["state"] != "wartet":
            return
        if not yes:
            item["state"] = "abgelehnt"
        elif time.monotonic() > item["until"]:
            item["state"] = "abgelaufen"
        else:
            item["state"] = "laeuft"
            async with self.lock:
                chosen = self.browser.active
                try:
                    # In the tab it was asked for, even if another one was chosen meanwhile.
                    await self.browser.hold(item["site"])
                    if site := self.browser.active:
                        with contextlib.suppress(Exception):
                            await self.browser.bring(site)
                    item["result"] = await action()
                except Refused as exc:
                    item["result"] = exc.reply()
                except Exception as exc:  # after a click nobody knows: never repeat
                    item["result"] = {
                        "ok": False,
                        "fehler": "unbestaetigt",
                        "hinweis": "Ausgang unklar. Nicht wiederholen, auf der Seite nachsehen.",
                        "grund": str(exc).splitlines()[0][:200],
                    }
                finally:
                    if chosen is not item["site"]:
                        self.browser.active = chosen
            item["state"] = "erledigt" if item["result"].get("ok") else "nicht_erledigt"
        with contextlib.suppress(Exception):
            await item["page"].close()

    def state(self, key: str) -> dict:
        item = self.items.get(key)
        if not item:
            raise Refused("nicht_gefunden", f"Freigabe {key} gibt es nicht.")
        if item["state"] == "wartet" and time.monotonic() > item["until"]:
            item["state"] = "abgelaufen"
        reply = {
            "ok": item["state"] in ("wartet", "laeuft", "erledigt"),
            "freigabe": key,
            "wofuer": item["title"],
            "zustand": item["state"],
        }
        if item["state"] == "wartet":
            reply["hinweis"] = (
                "Noch nichts geschehen. Der Mensch entscheidet per Klick im KiraBridge-Browser. "
                "Danach freigabe.stand abfragen."
            )
            if item["seen"] and not item["seen"]["sichtbar"]:
                reply["hinweis"] += (
                    " Das Fenster liegt hinter anderen: Der Mensch öffnet es über die Taskleiste."
                )
        if item["result"]:
            reply["ergebnis"] = item["result"]
        return reply
