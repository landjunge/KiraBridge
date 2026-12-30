"""The site profile for Kleinanzeigen: where things are, what needs a release, how a draft gets
into the form. Fields are found by what they are called on the page, not by hidden ids.

The terms of use (§ 5) forbid automated collecting of content without written consent. So lists
of other people's ads are never read here, and a login page or a block ends the work.
"""

import asyncio
import re
import time
from urllib.parse import quote, unquote, urlsplit

from . import drafts
from .session import same_value
from .store import Refused, euros, fold

ACT = re.compile(
    r"veröffentlich|aufgeben|inserier|einstell|send|schick|lösch|entfern|deaktivier|beend|verlänger"
    r"|reservier|verkauft|kauf|bezahl|zahl|bestell|buch|hochschieb|highlight|galerie|anbieten"
    r"|angebot machen|melde|bewert|folge|künd|speicher|bestätig|akzept|zustimm|merk|submit|delete"
    r"|publish|\bja\b",
    re.IGNORECASE,
)
HARMLESS = re.compile(
    r"^(weiter|zurück|abbrechen|schließen|vorschau|suchen?|finden|bearbeiten)$|^(alle|cookies?) "
    r"(ablehnen|einstellungen)$",
    re.IGNORECASE,
)
LOGIN = re.compile(r"einloggen|login|anmelden", re.IGNORECASE)
BLOCKED = re.compile(
    r"captcha|bist du ein (mensch|roboter)|ip-bereich.{0,30}gesperrt|zugriff.{0,20}verweigert"
    r"|access denied|ungewöhnliche(r|n)? (aktivität|zugriff)",
    re.IGNORECASE,
)
PUBLISH = re.compile(
    r"^(anzeige )?(kostenlos |jetzt )?(aufgeben|veröffentlichen|einstellen)$"
    r"|^(änderungen|anzeige) speichern$",
    re.IGNORECASE,
)
# What the site says after the click. That it has the ad does not mean anybody can see it yet.
DONE = re.compile(
    r"(anzeige|inserat|änderung).{0,60}(bald online|online|aktiv|geprüft|prüfen|aufgegeben"
    r"|veröffentlicht|gespeichert|erfolgreich|aktualisiert)",
    re.IGNORECASE | re.DOTALL,
)
NUMBER = re.compile(r"(?:/s-anzeige/[^?#]*?/|adId=|anzeige[/=-])(\d{5,})")
CONFIRM = re.compile(
    r"^(übernehmen|auswählen|fertig|weiter|bestätigen|kategorie wählen)$", re.IGNORECASE
)

# draft field -> what the form calls it
NAMES = {
    "titel": r"^(anzeigen)?titel|überschrift",
    "beschreibung": r"beschreibung",
    "preis": r"^preis( in|\b(?!.?(typ|art)))|betrag",
    "preisart": r"preis.?(typ|art|option)|verhandl",
    "zustand": r"zustand",
    "kategorie": r"kategorie",
    "versand": r"versand|lieferung",
    "plz": r"^plz|postleitzahl",
    "ort": r"^(ort|stadt)\b",
    "art": r"anzeigen?(typ|art)|ich (biete|suche)",
}
ALIASES = {
    "Festpreis": ("Festpreis", "FP"),
    "VB": ("VB", "Verhandlungsbasis"),
    "Zu verschenken": ("Zu verschenken", "Verschenken"),
    "Versand möglich": ("Versand möglich", "Versand"),
    "Nur Abholung": ("Nur Abholung", "Abholung"),
    "Angebot": ("Ich biete", "Angebot"),
    "Gesuch": ("Ich suche", "Gesuch"),
}
# Extras of the site that cost money. Nothing here ever ticks them, or publishes with one ticked.
PAID = re.compile(r"^(highlight|(wiederholtes )?hochschieben|top-anzeige|galerie)\b", re.IGNORECASE)
CLOSE = re.compile(r"^(schließen|abbrechen)$", re.IGNORECASE)
LEVEL = re.compile(r"#\?path=([^&]+)")
UNCHANGED = "unverändert"  # the category of an ad that is only being edited
PLACES = {
    "start": "/",
    "anzeige_aufgeben": "/p-anzeige-aufgeben.html",
    "meine_anzeigen": "/m-meine-anzeigen.html",
    "nachrichten": "/m-nachrichten.html",
    "suchauftraege": "/m-meine-suchen.html",
}


class Kleinanzeigen:
    name = "kleinanzeigen"

    def __init__(self, base: str = "https://www.kleinanzeigen.de"):
        self.base = base.rstrip("/")
        self.host = urlsplit(self.base).hostname
        self.port = urlsplit(self.base).port

    def allows(self, url: str) -> bool:
        parts = urlsplit(url)
        if parts.scheme != urlsplit(self.base).scheme or parts.port != self.port:
            return False
        host, bare = parts.hostname or "", self.host.removeprefix("www.")
        return host == self.host or host == bare or host.endswith("." + bare)

    def url(self, place: str) -> str:
        if place in PLACES:
            return self.base + PLACES[place]
        if place.startswith("/"):
            return self.base + place
        if place.startswith("http"):
            return place
        raise Refused("ort_unbekannt", f"'{place}' gibt es nicht.", moeglich=list(PLACES))

    def hidden(self, url: str) -> str:
        """Everywhere but on the person's own pages the overlay leaves out whatever is an ad."""
        return "" if re.match(r"/[mp]-", urlsplit(url).path) else "/s-anzeige/"

    def meaning(self, name: str) -> str:
        """What a control is for, as far as its own name says it."""
        for field, rule in NAMES.items():
            if re.search(rule, name, re.IGNORECASE):
                return f"Anzeige: {field}"
        return ""

    def needs_release(self, about: dict) -> bool:
        """Whether a plain click could publish, send, delete or buy something."""
        name = about.get("name", "").strip()
        if about["art"] == "link" and about.get("ziel", "").startswith("http"):
            return bool(re.search(r"lösch|delete|logout|deaktiv", name + about["ziel"], re.I))
        if about["art"] in ("feld", "auswahl", "datei"):
            return False
        return not name or (not HARMLESS.match(name) and bool(ACT.search(name)))

    def search_url(self, search: dict) -> str:
        """The address a person would reach by typing the search into the site."""
        words = quote("-".join(re.findall(r"\w+", search["begriffe"].casefold())))
        low, high = search.get("preis_von"), search.get("preis_bis")
        price = f"preis:{low or ''}:{high or ''}/" if low or high else ""
        return f"{self.base}/s-{price}{words}/k0"


def login_page(url: str) -> bool:
    parts = urlsplit(url)
    return (parts.hostname or "").startswith("login.") or bool(LOGIN.search(parts.path))


def stopped(view: dict, text: str = "") -> None:
    """Login and blocks are the person's business; there is no way around them here."""
    said = " ".join([view["titel"], *view["meldungen"], text[:3000]])
    if BLOCKED.search(said):
        raise Refused(
            "seite_sperrt",
            "Die Seite verlangt eine Prüfung oder sperrt den Zugriff. Hier endet die Hilfe: "
            "bitte selbst im Browser ansehen.",
        )
    if any(e.get("geheim") for e in view["elemente"]) or login_page(view["url"]):
        raise Refused(
            "anmeldung_noetig",
            "Bitte im KiraBridge-Browser selbst anmelden. Danach denselben Aufruf wiederholen.",
        )


def named(view: dict, pattern: str, *kinds: str) -> list[dict]:
    """Controls called so; only if there are none, those standing beside a label called so."""
    rule = re.compile(pattern, re.IGNORECASE)
    usable = [e for e in view["elemente"] if e["art"] in kinds and not e.get("gesperrt")]
    return [e for e in usable if rule.search(e["name"])] or [
        e for e in usable if rule.search(e.get("gehoert_zu", ""))
    ]


def shows(item: dict, value: str) -> bool:
    said = fold(f"{item['name']} {item.get('wert') or ''}")
    for longer in drafts.CONDITIONS:  # "Sehr Gut" does not show "Gut"
        if fold(value) != fold(longer) and fold(value) in fold(longer).split():
            said = said.replace(fold(longer), "")
    return any(re.search(rf"(^|\W){re.escape(fold(a))}($|\W)", said) for a in names_of(value))


def names_of(value: str) -> tuple:
    return ALIASES.get(value, (value,))


def in_front(view: dict, wanted: list[dict]) -> None:
    if any(e.get("verdeckt") for e in wanted):
        raise Refused(
            "etwas_davor",
            "Vor dem Formular liegt ein Hinweis der Seite. Ihn zuerst schließen.",
            knoepfe=[
                {"kennung": e["kennung"], "name": e["name"]}
                for e in view["elemente"]
                if e["art"] == "knopf"
                and e["im_bild"]
                and not (e.get("verdeckt") or e.get("gesperrt"))
                and e.get("bedienbar", True)
            ][:8],
        )


def steps_of(category: str) -> list[str]:
    return [s.strip() for s in re.split(r"\s*[>›]\s*|\s+/\s+", category) if s.strip()]


def levels(view: dict) -> dict[str, dict]:
    """The links of a category page by their place in the tree, such as 80/246/vasen."""
    links = [(LEVEL.search(e.get("ziel", "")), e) for e in view["elemente"]]
    return {unquote(m[1]): e for m, e in links if m}


def paid(view: dict) -> list[str]:
    return [e["name"] for e in view["elemente"] if e.get("wert") is True and PAID.search(e["name"])]


async def choose_category(browser, category: str) -> tuple[dict, bool]:
    """Where the site asks for the category on a page of its own, before the form.

    The form that follows, and whether the category was chosen on the way there."""

    async def until(found, seconds=8):
        end = time.monotonic() + seconds
        while True:
            view = await browser.settle()
            stopped(view)
            if (hit := found(view)) or time.monotonic() > end:
                return view, hit
            await asyncio.sleep(0.25)

    def title(view):
        return named(view, NAMES["titel"], "feld")

    view, _ = await until(lambda v: levels(v) or title(v))
    if title(view) or not levels(view):
        return view, False
    in_front(view, list(levels(view).values()))
    at = ""

    def below(view):
        return {p: e for p, e in levels(view).items() if p.rpartition("/")[0] == at}

    for step in steps_of(category):
        view, offered = await until(below, 4)
        hits = [p for p, e in offered.items() if fold(e["name"]) == fold(step)]
        if len(hits) != 1:
            raise Refused(
                "kategorie",
                f"„{step}“ steht nicht zur Wahl. Den Weg im Entwurf ändern.",
                moeglich=[e["name"] for e in offered.values()],
            )
        await browser.click(offered[hits[0]]["kennung"])
        at = hits[0]

    def further(view):
        return [e for e in view["elemente"] if e["art"] == "knopf" and fold(e["name"]) == "weiter"]

    view, ready = await until(lambda v: below(v) or further(v))
    if deeper := below(view):
        raise Refused(
            "kategorie",
            f"„{category}“ hat noch Unterkategorien. Eine davon im Entwurf ergänzen.",
            moeglich=[e["name"] for e in deeper.values()],
        )
    if len(ready) != 1 or f"path={at}" not in unquote(view["url"]):
        raise Refused("kategorie", "Die Seite hat die Kategorie nicht übernommen. Bitte ansehen.")
    await browser.click(ready[0]["kennung"])
    view, there = await until(title, 15)
    if not there:
        raise Refused("kein_formular", "Nach der Kategorie kam kein Formular. Bitte ansehen.")
    return view, True


class Form:
    """Puts one draft into the open form, field by field, each read back."""

    def __init__(self, browser, draft: dict, files: list):
        self.browser, self.draft, self.files = browser, draft, files
        self.done: dict = {}
        self.open: dict = {}

    async def fill(self) -> dict:
        view = await self.browser.settle()
        stopped(view)
        if not any(
            named(view, NAMES[f], "feld", "knopf", "auswahl") for f in ("titel", "kategorie")
        ):
            raise Refused(
                "kein_formular",
                "Hier ist kein Anzeigenformular zu sehen. Mit browser.sehen nachsehen.",
                seite=view["titel"],
            )
        first = [e for f in ("titel", "kategorie") for e in named(view, NAMES[f], "feld", "knopf")]
        in_front(view, first)
        # The category changes which fields there are, so it goes before them.
        if (await self.browser.note()).get("kategorie") == self.draft.get("kategorie"):
            self.done["kategorie"] = self.draft["kategorie"]  # chosen on the page before the form
        for field in ("art", "titel", "kategorie", "zustand", "beschreibung", "preisart", "preis"):
            await self.one(field)
        for field in ("versand", "plz", "ort"):
            await self.one(field)
        await self.pictures()
        await self.for_the_person()
        return {"ausgefuellt": self.done, "offen": self.open}

    async def for_the_person(self) -> None:
        """What the page still wants or has preset, and what is not in the draft."""
        view = await self.browser.look()
        choices = [e for e in view["elemente"] if isinstance(e.get("wert"), bool)]
        direct = [e for e in choices if "direkt kaufen" in fold(e["name"])]
        if direct and not any(e["wert"] for e in direct):
            self.open["direkt_kaufen"] = "Ja oder Nein entscheidet der Mensch auf der Seite."
        preset = [e["name"] for e in choices if e["wert"] and e["name"] in drafts.SHIPPING]
        if not self.draft.get("versand") and preset:
            self.open["versand"] = f"Fehlt im Entwurf. Die Seite gibt „{preset[0]}“ vor."
        ways = [e["name"] for e in view["elemente"] if e["name"].startswith("Versandmethoden ")]
        if ways and preset != ["Nur Abholung"]:
            said = ways[0].removeprefix("Versandmethoden auswählen").strip()
            self.open["versandmethoden"] = f"Vorgabe der Seite, bitte prüfen: {said or 'keine'}"
        if extra := paid(view):
            self.open["kostenpflichtig"] = f"Bitte abwählen: {', '.join(extra)}"

    async def one(self, field: str) -> None:
        value = self.draft.get(field)
        if (
            field in self.done
            or value in (None, "")
            or (field == "preis" and self.draft.get("preisart") == "Zu verschenken")
        ):
            return
        if (field == "art" and value == "Angebot") or value == UNCHANGED:
            return  # what the form starts with
        try:
            self.done[field] = await (
                self.type(field, str(value))
                if field in ("titel", "beschreibung", "preis", "plz")
                else self.pick(field, value)
            )
        except Refused as exc:
            self.open[field] = exc.message

    async def until(self, found, seconds: float = 4) -> bool:
        """Pages take a choice over after a while; only then what they show counts."""
        end = time.monotonic() + seconds
        while not found((await self.browser.settle())["elemente"]):
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.25)
        return True

    async def type(self, field: str, value: str) -> str:
        hits = named(await self.browser.look(), NAMES[field], "feld")
        if len(hits) != 1:
            raise Refused("feld", "Feld nicht gefunden." if not hits else "Mehrere Felder passen.")
        if same_value(value, hits[0].get("wert", "")):
            return value[:80]
        about = await self.browser.fill(hits[0]["kennung"], value)
        await self.browser.settle()
        return str(about["wert"])[:80]

    async def pick(self, field: str, value: str) -> str:
        view = await self.browser.look()
        rule = re.compile(NAMES[field], re.IGNORECASE)
        # Radios and tiles: the choice itself is on the page.
        tiles = [
            e
            for e in view["elemente"]
            if e["art"] == "auswahl"
            and isinstance(e.get("wert"), bool)
            and any(fold(e["name"]) == fold(a) for a in names_of(value))
        ]
        beside = [e for e in tiles if rule.search(e.get("gehoert_zu", ""))] or tiles
        if len(beside) == 1:
            if not beside[0]["wert"]:
                await self.browser.fill(beside[0]["kennung"], "ja")
                await self.browser.settle()
            chosen = beside[0]["kennung"]
            if await self.until(
                lambda v: any(e["kennung"] == chosen and e.get("wert") is True for e in v)
            ):
                return value
            raise Refused("auswahl", "Die Seite hat die Auswahl nicht übernommen.")
        hits = [
            e
            for e in named(view, NAMES[field], "auswahl", "knopf", "feld", "link")
            if not isinstance(e.get("wert"), bool)
        ]
        if len(hits) != 1:
            raise Refused("auswahl", "Auswahl nicht gefunden." if not hits else "Mehrere passen.")
        item = hits[0]
        if field == "kategorie" and item["art"] == "link":
            raise Refused("auswahl", "Die Kategorie hier bitte selbst auf der Seite ändern.")
        if options := item.get("moeglich"):
            match = [o for o in options if any(fold(o) == fold(a) for a in names_of(value))] or [
                o for o in options if shows({"name": o}, value)
            ]
            if len(match) != 1:
                raise Refused("auswahl", f"Möglich sind: {', '.join(options)}")
            return (await self.browser.fill(item["kennung"], match[0]))["wert"]
        if item["art"] == "feld":
            if shows({"name": "", "wert": item.get("wert")}, value):
                return str(item["wert"])
            return str((await self.browser.fill(item["kennung"], value))["wert"])
        steps = steps_of(value) if field == "kategorie" else [value]
        if shows(item, steps[-1]):
            return steps[-1]
        return await self.menu(field, item, steps)

    async def menu(self, field: str, item: dict, steps: list[str]) -> str:
        """A drawn menu or a picker with levels: open it, take each step, see what it shows."""
        before = {e["kennung"] for e in (await self.browser.look())["elemente"]}
        await self.browser.click(item["kennung"])
        for step in steps:
            end = time.monotonic() + 5
            while True:  # a dialog may take its time to appear
                view = await self.browser.settle()
                fresh = [e for e in view["elemente"] if e["kennung"] not in before]
                hits = [
                    e
                    for e in fresh or view["elemente"]
                    if any(fold(e["name"]) == fold(a) for a in names_of(step))
                ]
                if len(hits) == 1 or time.monotonic() > end:
                    break
                await asyncio.sleep(0.25)
            if len(hits) != 1:
                # An open dialog would lie on everything that comes after.
                away = [e for e in fresh if e["art"] == "knopf" and CLOSE.match(e["name"])]
                if away:
                    await self.browser.click(away[-1]["kennung"])
                offered = [e["name"] for e in fresh if e["name"]][:40]
                raise Refused("auswahl", f"'{step}' steht nicht zur Wahl. Möglich: {offered}")
            await self.browser.click(hits[0]["kennung"])

        def taken(elements):
            hits = named({"elemente": elements}, NAMES[field], "auswahl", "knopf", "link")
            return any(shows(e, steps[-1]) for e in hits)

        view = await self.browser.settle()
        if not taken(view["elemente"]):
            buttons = [
                e
                for e in view["elemente"]
                if e["art"] == "knopf" and e["kennung"] not in before and CONFIRM.match(e["name"])
            ]
            if len(buttons) == 1:
                await self.browser.click(buttons[0]["kennung"])
        if not await self.until(taken):
            raise Refused("auswahl", "Gewählt, aber die Seite zeigt es nicht an. Bitte ansehen.")
        return steps[-1]

    async def pictures(self) -> None:
        if not self.files:
            return
        mark = photo_mark(self.draft, self.files)
        if (await self.browser.note()).get("fotos") == mark:
            self.done["fotos"] = f"{len(self.files)}, schon übergeben"
            return
        inputs = [e for e in (await self.browser.look())["elemente"] if e["art"] == "datei"]
        if len(inputs) != 1:
            self.open["fotos"] = (
                "Feld für Fotos nicht gefunden." if not inputs else "Mehrere Felder."
            )
            return
        before = await self.browser.pictures()
        if before["eigene"]:
            self.open["fotos"] = (
                f"Im Formular liegen schon {before['eigene']} andere Fotos. Bitte dort entfernen."
            )
            return
        # One after the other: handed over together they may arrive in any order, and the first
        # one is the title picture.
        row, in_order = [], True
        for count, file in enumerate(self.files, 1):
            inputs = [e for e in (await self.browser.look())["elemente"] if e["art"] == "datei"]
            if len(inputs) != 1:
                break
            await self.browser.upload(inputs[0]["kennung"], [file])
            now = await self.shown(before, count)
            in_order = in_order and now["reihe"][: len(row)] == row
            row = now["reihe"]
            if now["zahl"] != count:
                break
        shown = (await self.shown(before, len(self.files), 2))["zahl"]
        if shown == len(self.files):
            await self.browser.note(fotos=mark)
        if shown != len(self.files):
            self.open["fotos"] = (
                f"{shown} von {len(self.files)} Fotos sind zu sehen. Bitte ansehen, "
                "fehlende dort hinzufügen."
            )
        elif not in_order:
            self.open["fotos"] = f"{shown} sichtbar, aber umgeordnet. Bitte das Titelbild prüfen."
        else:
            self.done["fotos"] = f"{shown} sichtbar, einzeln in der Reihenfolge des Entwurfs"

    async def shown(self, before: dict, wanted: int, seconds: float = 20) -> dict:
        end, last = time.monotonic() + seconds, -1
        while True:
            now = await self.browser.pictures()
            now["zahl"] = max(0, now["eigene"] + now["andere"] - before["andere"])
            if (now["zahl"] >= wanted and now["zahl"] == last) or time.monotonic() > end:
                return now
            last = now["zahl"]
            await asyncio.sleep(0.25)


def photo_mark(draft: dict, files: list) -> str:
    return f"{draft['id']}:{','.join(p.name for p in files)}"


def differences(view: dict, draft: dict) -> list[str]:
    """Text fields of the open form that do not say what the draft says."""
    wrong = []
    for field in ("titel", "beschreibung", "preis", "plz"):
        value = draft.get(field)
        if value is None or (field == "preis" and draft.get("preisart") == "Zu verschenken"):
            continue
        hits = named(view, NAMES[field], "feld")
        said = str(hits[0].get("wert", "")) if len(hits) == 1 else ""
        same = euros(said) == value if field == "preis" else said.split() == str(value).split()
        if not same:
            wrong.append(field)
    return wrong


def from_form(view: dict) -> dict:
    """The person's own ad, as its edit form shows it, in the fields of a draft."""
    found = {}
    for field in ("titel", "beschreibung", "preis", "plz"):
        hits = named(view, NAMES[field], "feld")
        if len(hits) == 1 and hits[0].get("wert"):
            found[field] = hits[0]["wert"]
    for field, allowed in (
        ("preisart", drafts.PRICES),
        ("zustand", drafts.CONDITIONS),
        ("versand", drafts.SHIPPING),
    ):
        for value in allowed:
            tiles = [
                e
                for e in view["elemente"]
                if e.get("wert") is True
                and any(fold(e["name"]) == fold(a) for a in names_of(value))
            ]
            menus = [
                e
                for e in named(view, NAMES[field], "auswahl", "knopf")
                if not isinstance(e.get("wert"), bool)
                and shows({"name": e.get("wert") or e["name"]}, value)
            ]
            if tiles or menus:
                found[field] = value
    return drafts.cleaned(found)


STATES = (
    *("reserviert", "gelöscht", "deaktiviert", "abgelaufen"),
    *("bald online", "in prüfung", "wird geprüft", "pausiert", "aktiv"),
)
WAITING = ("bald online", "in prüfung", "wird geprüft")


def own_ads(rows: list[dict]) -> list[dict]:
    """The person's own ads from their own list."""
    found = {}
    for row in rows:
        number = row["nummer"] or next(
            (m[1] for link in row["links"] if (m := NUMBER.search(link))), ""
        )
        if not number:
            continue
        lines = [t.strip() for t in row["text"].splitlines() if t.strip()]
        priced = [t for t in lines if "€" in t or "verschenken" in t.casefold()]
        buttons = {fold(b["name"]) for b in row["bedienung"]}
        said = " ".join(t for t in lines if fold(t) not in buttons).casefold()
        found[number] = {
            "anzeige": number,
            "titel": row["kopf"] or (lines[0] if lines else ""),
            "preis": priced[0] if priced else None,
            "zustand": next((s for s in STATES if s in said), "aktiv"),
            "laeuft_bis": next(
                (m[0] for m in [re.search(r"\d{2}\.\d{2}\.\d{4}", said)] if m), None
            ),
            "bedienung": row["bedienung"],
        }
    return list(found.values())
