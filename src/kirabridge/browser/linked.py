"""Websites that are only linked to: their pages and searches open in the person's own Chrome, a
text is checked and laid ready, and the limits are told. Nothing there is read or pressed.

Each website is one file in ``links/``. This module makes its cards from it: ``<key>.oeffnen``,
``.suchen``, ``.text``, ``.grenzen`` and, where the website offers it, ``.entwurf`` and
``.stand``, and for shops ``.bedingungen``."""

import asyncio
import json
import re
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

from . import statuspage
from .bidding import cents
from .cards import WITHOUT_BROWSER, card
from .discord import length
from .handover import copy, open_link
from .offers import CLOSED
from .store import Refused, fold

FOLDER = Path(__file__).parent / "links"
SITES = {p.stem: json.loads(p.read_text("utf-8")) for p in sorted(FOLDER.glob("*.json"))}
PATH = re.compile(r"/[\w%.~@+:/,()=-]*", re.ASCII)
# A link from a chat must not sign in, sign out, pay or delete. Those the person opens alone.
NEVER = re.compile(
    r"/(?:accounts/|uas/|m/|[a-z]{2}(?:-[a-z]{2})?/)?"
    r"(?:log-?(?:in|out)|sign-?(?:in|up|out)|o?auth2?|checkout|delete|unsubscribe|deactivate|"
    r"confirm|redirect)(?:\.php)?(?:/|$)",
    re.IGNORECASE,
)
FAULTS = {
    "links": ("Ein Link", r"https?:|www\.|\b[\w-]{2,}\.(?:de|com|net|org|eu|info|shop|at|ch)\b"),
    "email": ("Eine E-Mail-Adresse", r"\S+@\S+\.\w{2,}"),
    "telefon": ("Eine Telefonnummer", r"(?<![\d.,])(?:\+|0)\d(?:[ /()-]*\d){6,}"),
    "schluessel": (
        "Ein geheimer Schlüssel",
        r"\bsk-[\w-]{16,}|\bgh[pousr]_\w{20,}|\bgithub_pat_\w{20,}|\bAKIA[A-Z0-9]{16}\b|"
        r"-----BEGIN [A-Z ]*PRIVATE KEY",
    ),
}


def own_link(site: dict, link: str) -> str | None:
    """A link into this website, reduced to its place: what is attached to it falls away."""
    link = str(link).strip()
    try:
        parts = urlsplit(link)
        port = parts.port
    except ValueError:
        return None
    if (
        re.search(r"[\s\\]", link)
        or parts.scheme != "https"
        or port
        or "@" in parts.netloc
        or parts.hostname not in site["hosts"]
        or not PATH.fullmatch(parts.path or "/")
        or NEVER.match(parts.path)
    ):
        return None
    kept = [(k, v) for k, v in parse_qsl(parts.query) if k in site.get("behalten", ())]
    return f"https://{parts.hostname}{parts.path or '/'}" + (f"?{urlencode(kept)}" if kept else "")


def named_place(site: dict, kind: str, name: str) -> tuple[str, str]:
    """A profile, channel or repository by its name."""
    place = site["namen"][kind]
    name = str(name).strip()
    for prefix in place.get("ohne", ()):
        name = name.removeprefix(prefix)
    if not re.fullmatch(place["form"], name, re.ASCII):
        raise Refused("name_unklar", f"Gebraucht wird {place['gebraucht']}.")
    return f"{place['titel']} {name}", place["link"].format(quote(name, safe="/@.:~"))


async def hand_over(desk, site: dict, title: str, link: str, more: str = "") -> dict:
    await asyncio.to_thread(desk.open_link or open_link, link)
    return {
        "geoeffnet": title,
        "link": link,
        "hinweis": f"Der Link ist an Chrome übergeben. Was {site['name']} dort zeigt, sieht nur "
        f"der Mensch; ohne Anmeldung kann die Anmeldeseite erscheinen.{more}",
    }


def add_open(key: str, site: dict) -> None:
    kinds = site.get("namen", {})
    takes = {"ort": f"{', '.join(site['orte'])} oder ein Link von {site['name']}; leer = start"}
    if kinds:
        takes["ort"] = f"{', '.join([*site['orte'], *kinds])} oder ein Link; leer = start"
        takes["name"] = "nur dazu: " + "; ".join(f"{k}: {v['gebraucht']}" for k, v in kinds.items())

    async def run(desk, ort="", name=""):
        word = fold(ort) or "start"
        word = site.get("woerter", {}).get(word, word)
        if word in kinds:
            return await hand_over(desk, site, *named_place(site, word, name))
        if str(name).strip():
            raise Refused("angaben_falsch", f"name gehört nur zu: {', '.join(kinds)}.")
        if word in site["orte"]:
            return await hand_over(desk, site, *site["orte"][word])
        if link := own_link(site, ort):
            return await hand_over(desk, site, "Link", link)
        raise Refused(
            "ort_unbekannt",
            f"Das ist weder ein Bereich noch ein erlaubter Link von {site['name']}.",
            bereiche=[*site["orte"], *kinds],
        )

    card(f"{key}.oeffnen", f"{site['name']} im Chrome des Menschen öffnen", "bedienen", **takes)(
        run if kinds else lambda desk, ort="": run(desk, ort)
    )


def filtered(filters: dict, given: dict) -> dict:
    """The chosen filters as the website writes them in its addresses."""
    chosen = {}
    for name, value in given.items():
        if not str(value).strip():
            continue
        if "betrag" in filters[name]:
            amount = cents(value, name)
            whole, rest = divmod(amount, 100)
            chosen[filters[name]["betrag"]] = f"{whole}.{rest:02d}" if rest else str(whole)
            continue
        known = filters[name]["werte"]
        if fold(value) not in known:
            raise Refused("angaben_falsch", f"{name}: {', '.join(known)} oder leer.")
        chosen |= known[fold(value)]
    return chosen


def elsewhere(key: str) -> str:
    """Opening a search is no result. Says where offers come from, or that none do."""
    if key == "lapstore":
        return "Diese Karte öffnet nur die Suche. Echte Angebote liefert angebote.suchen."
    if key in CLOSED:
        return f"Keine. {CLOSED[key][1]} Lesbare Marktplätze durchsucht angebote.suchen."
    return "Liest KiraBridge nicht aus."


def add_search(key: str, site: dict) -> None:
    search = site["suche"]
    filters, inside = search.get("filter", {}), search.get("in")
    takes = {"suche": "*was gesucht wird"}
    takes |= {
        n: f.get("text") or f"{', '.join(f['werte'])}; leer = alles" for n, f in filters.items()
    }
    if inside:
        takes[inside["angabe"]] = f"nur dort suchen: {inside['gebraucht']}"

    async def run(desk, suche, **given):
        wanted = " ".join(str(suche).split())
        if not 1 <= len(wanted) <= 200:
            raise Refused("angaben_falsch", "Der Suchtext hat 1 bis 200 Zeichen.")
        base, query = search["link"], dict(search.get("immer", {}))
        if search.get("im_pfad"):  # the words are part of the address
            wanted = " ".join(re.findall(r"\w+", wanted))
            if not wanted:
                raise Refused("angaben_falsch", "Der Suchtext braucht Buchstaben oder Ziffern.")
            base = base.format(quote(wanted.replace(" ", "-")))
        place = str(given.pop(inside["angabe"], "") if inside else "").strip()
        if place:
            for prefix in inside.get("ohne", ()):
                place = place.removeprefix(prefix)
            if not re.fullmatch(inside["form"], place, re.ASCII):
                raise Refused("name_unklar", f"Gebraucht wird {inside['gebraucht']}.")
            base = inside.get("link", base).format(place)
            query |= inside.get("immer", {})
        text = (
            f"{inside['davor'].format(place)} {wanted}" if place and "davor" in inside else wanted
        )
        if "davor" in search:
            text = f"{search['davor']} {text}"
        query |= ({search["wort"]: text} if "wort" in search else {}) | filtered(filters, given)
        base = query.pop("_link", base)  # some websites keep each kind of hit at its own address
        link = f"{base}?{urlencode(query)}" if query else base
        answer = await hand_over(desk, site, "Suche", link)
        if "ueber" in search:
            answer["hinweis"] = (
                f"{search['ueber']} zeigt in Chrome Seiten von {site['name']}. Preis und "
                "Verfügbarkeit gelten erst auf der Seite selbst."
            )
        return {**answer, "gesucht": wanted, "treffer": elsewhere(key)}

    card(
        f"{key}.suchen",
        f"{site['name']}-Suche öffnen; die Treffer liest der Mensch",
        "bedienen",
        **takes,
    )(run)


def faults(kind: dict, text: str) -> list[str]:
    found = []
    most, size = kind.get("hoechstens"), length(text)
    if most and size > most:
        found.append(f"{size} Zeichen, das Feld nimmt nach bisherigem Stand höchstens {most}.")
    tags = len(re.findall(r"(?<!\w)#\w+", text))
    if "hashtags" in kind and tags > kind["hashtags"]:
        found.append(
            f"{tags} Hashtags, nach bisherigem Stand sind höchstens {kind['hashtags']} möglich."
        )
    for name in kind.get("prueft", ()):
        title, form = FAULTS[name]
        if re.search(form, text, re.IGNORECASE):
            found.append(f"{title} steht im Text. {kind.get('grund', '')}".strip())
    return found


def add_text(key: str, site: dict) -> None:
    kinds = site["texte"]
    first = next(iter(kinds))

    async def run(desk, text, art=""):
        name = fold(art) or first
        if name not in kinds:
            raise Refused("angaben_falsch", f"art: {', '.join(kinds)}.")
        kind = kinds[name]
        text = " ".join(str(text).split()) if kind.get("zeile") else str(text).strip()
        if not text:
            raise Refused("angaben_falsch", "Der Text ist leer.")
        found = faults(kind, text)
        copied = await asyncio.to_thread(desk.copy or copy, text)
        return {
            "veroeffentlicht": False,
            "art": name,
            "text": text,
            "zeichen": length(text),
            "beanstandet": found,
            "in_zwischenablage": copied,
            **({"beachten": kind["beachten"]} if "beachten" in kind else {}),
            "hinweis": (
                "Der Text liegt in der Zwischenablage, der vorige Inhalt ist ersetzt. "
                if copied
                else "Die Zwischenablage war nicht erreichbar; den Text aus 'text' übernehmen. "
            )
            + f"Einfügen, Prüfen und Absenden macht der Mensch auf {site['name']}."
            + (" Vorher sagen, was beanstandet ist." if found else ""),
        }

    card(
        f"{key}.text",
        f"Text für {site['name']} prüfen und zum Einfügen bereitlegen; nichts wird gesendet",
        "bedienen",
        text="*fertiger Text",
        art=f"{', '.join(kinds)}; leer = {first}",
    )(run)


def add_draft(key: str, site: dict) -> None:
    """The website's own form, opened with the text already in it. The person sends it."""
    draft = site["entwurf"]
    fields = draft["felder"]
    takes = {"ziel": f"*{draft['gebraucht']}"} | {n: f["text"] for n, f in fields.items()}

    async def run(desk, ziel, **given):
        ziel = str(ziel).strip()
        for prefix in draft.get("ohne", ()):
            ziel = ziel.removeprefix(prefix)
        if not re.fullmatch(draft["form"], ziel, re.ASCII):
            raise Refused("name_unklar", f"Gebraucht wird {draft['gebraucht']}.")
        given = {n: str(v).strip() for n, v in given.items() if str(v).strip()}
        found = [w for n, v in given.items() for w in faults(site["texte"][fields[n]["art"]], v)]
        if secret := next((w for w in found if w.startswith(FAULTS["schluessel"][0])), None):
            raise Refused("schluessel_im_text", f"{secret} So ein Link bliebe im Browserverlauf.")
        query = draft.get("immer", {}) | {fields[n]["wort"]: v for n, v in given.items()}
        link = f"{draft['link'].format(quote(ziel, safe='/'))}?{urlencode(query)}"
        if len(link) > 6000:
            raise Refused("zu_lang", f"Für einen Link zu lang. {key}.text legt den Text bereit.")
        answer = await hand_over(desk, site, f"Entwurf für {ziel}", link)
        return {
            **answer,
            "gesendet": False,
            "beanstandet": found,
            "hinweis": f"{answer['hinweis']} Prüfen und Absenden macht der Mensch.",
        }

    card(
        f"{key}.entwurf",
        f"{draft['titel']}; gesendet wird nichts",
        "bedienen",
        **takes,
    )(run)


def add_limits(key: str, site: dict) -> None:
    async def run(desk):
        return dict(site["grenzen"])

    card(f"{key}.grenzen", f"Was bei {site['name']} nicht geht, was Geld kostet und warum")(run)


def add_terms(key: str, site: dict) -> None:
    async def run(desk):
        return dict(site["bedingungen"])

    card(
        f"{key}.bedingungen",
        f"Zustandsstufen, Garantie, Rückgabe, Versand und Verkäufer bei {site['name']}",
    )(run)


def add_state(key: str, site: dict) -> None:
    async def run(desk):
        address = site["status"].rstrip("/") + "/api/v2/summary.json"
        return await asyncio.to_thread(
            statuspage.told, lambda: statuspage.fetch(address), site["name"], site["status"]
        )

    card(f"{key}.stand", f"Läuft {site['name']} gerade? Offizielle Statusseite")(run)


for _key, _site in SITES.items():
    WITHOUT_BROWSER.add(_key)
    add_open(_key, _site)
    if "suche" in _site:
        add_search(_key, _site)
    add_text(_key, _site)
    if "entwurf" in _site:
        add_draft(_key, _site)
    add_limits(_key, _site)
    if "bedingungen" in _site:
        add_terms(_key, _site)
    if "status" in _site:
        add_state(_key, _site)
