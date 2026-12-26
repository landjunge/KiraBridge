"""Discord without touching Discord: its links, a text ready to paste, its public status page.

Discord forbids changing the look of its client, automating what an account does and collecting
its content (platform manipulation policy, guideline 14, terms). So there is no overlay here, no
reading of messages and no sending. These cards work without the browser service and without
Discord's data; the person pastes and sends."""

import asyncio
import contextlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request

from .cards import card
from .store import Refused, Shelf, fold, now

LIMIT = 2000  # characters of a message without Nitro
START_SECONDS = 5  # a Chrome still running after this has taken the link
STATUS = "https://discordstatus.com/api/v2/summary.json"
PLACE = re.compile(
    r"https://(?:(?:www|ptb|canary)\.)?(?:discord|discordapp)\.com/channels/"
    r"(?:@me(?:/(\d{17,20}))?|(\d{17,20})(?:/(\d{17,20}))?)(?:/\d{17,20})?/?"
)
HOME = "https://discord.com/channels/@me"
WORDS = {
    "operational": "läuft",
    "degraded_performance": "langsam",
    "partial_outage": "teilweise gestört",
    "major_outage": "gestört",
    "under_maintenance": "Wartung",
}
OVERALL = {
    "none": "läuft",
    "minor": "kleine Störung",
    "major": "große Störung",
    "critical": "schwere Störung",
    "maintenance": "Wartung",
}


def address(link: str) -> str:
    """The link of a place, in one spelling and without anything attached to it."""
    link = str(link).strip()
    if not (hit := PLACE.fullmatch(link)):
        raise Refused(
            "link_falsch",
            "Gebraucht wird ein Discord-Link wie https://discord.com/channels/123…/456…. "
            "In Discord: Rechtsklick auf den Kanal, dann „Link kopieren“.",
        )
    direct, server, channel = hit.groups()
    if server:
        return f"https://discord.com/channels/{server}" + (f"/{channel}" if channel else "")
    return HOME + (f"/{direct}" if direct else "")


def places(desk) -> Shelf:
    return Shelf(desk.folder, "discord-orte", "o")


def find_place(desk, wanted: str) -> dict:
    """The one saved place a name means; a link and the home of Discord work unsaved."""
    kept = places(desk).all()
    word = fold(wanted).lstrip("#")
    exact = [p for p in kept if word in (p["id"], fold(p["name"]).lstrip("#"))]
    # What the person named wins over the words that otherwise mean the home of Discord.
    if not exact and word in ("", "start", "startseite", "discord", "home", "freunde", "@me"):
        return {"name": "Startseite", "link": HOME}
    if not exact and str(wanted).strip().startswith("http"):
        return {"name": "Link", "link": address(wanted)}
    hits = exact or [p for p in kept if word in fold(p["name"])]
    if len(hits) == 1:
        return hits[0]
    names = [p["name"] for p in hits or kept][:20]
    if hits:
        raise Refused("mehrdeutig", f"„{wanted}“ passt zu mehreren Orten. Welcher?", orte=names)
    raise Refused(
        "ort_unbekannt",
        f"„{wanted}“ ist nicht gemerkt. Den Discord-Link erfragen und mit discord.merken ablegen.",
        orte=names,
    )


def length(text: str) -> int:
    """As the web client counts: a smiley beyond the basic plane is two."""
    return len(text.encode("utf-16-le")) // 2


def parts(text: str, most: int = LIMIT) -> list[str]:
    """The text in messages that fit, cut at paragraphs, else lines, else words. Nothing is lost
    but the blank at a cut."""
    done, rest = [], text.strip()
    while length(rest) > most:
        end, room = 0, most
        for letter in rest:
            room -= length(letter)
            if room < 0:
                break
            end += 1
        head = rest[:end]
        at = next((i for gap in ("\n\n", "\n", " ") if (i := head.rfind(gap)) > end // 2), end)
        done.append(rest[:at].rstrip())
        rest = rest[at:].lstrip()
    return [*done, rest] if rest else done


def open_link(link: str) -> None:
    """A click on a link, as from a mail: in the person's Chrome, with their own sign-in."""
    from .service import chrome_command

    try:
        started = subprocess.Popen(
            [*chrome_command(), link],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise Refused("chrome_fehlt", "Google Chrome ließ sich nicht starten.") from exc
    try:
        failed = started.wait(START_SECONDS)
    except subprocess.TimeoutExpired:
        return  # Linux: this is the Chrome the person now uses. It must go on running.
    if failed:
        raise Refused("chrome_fehlt", "Google Chrome hat den Link nicht angenommen.")


def copy(text: str) -> bool:
    """Puts the text on the clipboard. False when this system has no program for it."""
    if sys.platform == "darwin":
        command, data = ["/usr/bin/pbcopy"], text.encode()
    elif sys.platform == "win32":
        command, data = ["clip.exe"], b"\xff\xfe" + text.replace("\n", "\r\n").encode("utf-16-le")
    elif shutil.which("wl-copy"):
        command, data = ["wl-copy"], text.encode()
    elif shutil.which("xclip"):
        command, data = ["xclip", "-selection", "clipboard"], text.encode()
    else:
        return False
    # Without LANG a program started by the system would take the letters for MacRoman.
    env = {"LC_CTYPE": "UTF-8"} if sys.platform == "darwin" else None
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        # wl-copy and xclip stay behind to serve the clipboard, so their output is not awaited.
        done = subprocess.run(
            command,
            input=data,
            timeout=10,
            env=env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return done.returncode == 0
    return False


def fetch_status() -> dict:
    request = urllib.request.Request(STATUS, headers={"User-Agent": "KiraBridge"})
    with urllib.request.urlopen(request, timeout=8) as answer:
        return json.loads(answer.read(2_000_000))


@card("discord.stand", "Läuft Discord gerade? Offizielle Statusseite")
async def discord_state(desk):
    try:
        data = await asyncio.to_thread(fetch_status)
        overall = data["status"]["indicator"]
        broken = [
            {"dienst": c["name"], "zustand": WORDS.get(c["status"], c["status"])}
            for c in data["components"]
            if c["status"] != "operational" and not c.get("group")
        ]
        trouble = [
            {"meldung": i["name"], "seit": i["created_at"], "stand": i["status"]}
            for i in data["incidents"]
        ]
        planned = [
            {"wartung": m["name"], "ab": m["scheduled_for"]} for m in data["scheduled_maintenances"]
        ]
        since = data["page"]["updated_at"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise Refused(
            "status_unbekannt",
            "Discords Statusseite antwortet nicht. Ob Discord läuft, ist damit offen.",
        ) from exc
    return {
        "zustand": OVERALL.get(overall, overall),
        "gestoert": broken[:15],
        "stoerungen": trouble[:5],
        "wartungen": planned[:5],
        "statusseite_vom": since,
        "abgefragt": now(),
        "quelle": "https://discordstatus.com",
    }


@card("discord.orte", "Gemerkte Discord-Server und -Kanäle")
async def discord_places(desk):
    kept = [{k: p[k] for k in ("id", "name", "link")} for p in places(desk).all()]
    more = {} if kept else {"hinweis": "Noch keine Orte gemerkt. discord.merken legt einen an."}
    return {"orte": kept, **more}


@card(
    "discord.merken",
    "Discord-Server oder -Kanal unter einem Namen merken",
    "schreiben",
    name="*wie der Mensch den Ort nennt, z. B. Community Ankündigungen",
    link="*Discord-Link des Kanals oder Servers",
)
async def discord_keep(desk, name, link):
    name, link, shelf = " ".join(str(name).split())[:80], address(link), places(desk)
    if not fold(name):
        raise Refused("angaben_falsch", "Der Ort braucht einen Namen.")
    same = next((p for p in shelf.all() if fold(p["name"]) == fold(name)), None)
    if same and same["link"] == link:
        return {"ort": same["id"], "name": same["name"], "link": link, "neu": False}
    if same:
        raise Refused(
            "name_vergeben",
            f"„{same['name']}“ zeigt schon auf einen anderen Ort. Anderen Namen wählen oder erst "
            "discord.vergessen.",
            link=same["link"],
        )
    kept = shelf.add({"name": name, "link": link})
    return {"ort": kept["id"], "name": name, "link": link, "neu": True}


@card(
    "discord.vergessen",
    "Gemerkten Discord-Ort hier löschen; in Discord ändert sich nichts",
    "schreiben",
    ort="*Name oder Kennung aus discord.orte",
)
async def discord_forget(desk, ort):
    place = find_place(desk, ort)
    if "id" not in place:
        raise Refused("ort_unbekannt", "Nur gemerkte Orte lassen sich vergessen.")
    places(desk).remove(place["id"])
    return {"vergessen": place["name"], "link": place["link"]}


@card(
    "discord.oeffnen",
    "Discord im Chrome des Menschen öffnen, auf Wunsch an einem gemerkten Ort",
    "bedienen",
    ort="gemerkter Name oder Discord-Link; leer = Startseite mit Freunden und Direktnachrichten",
)
async def discord_open(desk, ort=""):
    place = find_place(desk, ort)
    await asyncio.to_thread(desk.open_link or open_link, place["link"])
    return {
        "geoeffnet": place["name"],
        "link": place["link"],
        "hinweis": "Der Link ist an Chrome übergeben. Was Discord dort zeigt, sieht nur der "
        "Mensch; ohne Anmeldung erscheint die Anmeldeseite.",
    }


@card(
    "discord.nachricht",
    "Discord-Nachricht prüfen und zum Einfügen bereitlegen; gesendet wird nichts",
    "bedienen",
    text="*fertiger Text der Nachricht",
    ort="gemerkter Name oder Link; wird geöffnet. Leer = nichts öffnen",
    teil="bei langem Text: welcher Teil in die Zwischenablage soll, ab 1",
)
async def discord_message(desk, text, ort="", teil=1):
    pieces = parts(str(text))
    if not pieces:
        raise Refused("angaben_falsch", "Der Text ist leer.")
    try:
        number = int(teil)
    except (TypeError, ValueError):
        number = 0
    if not 1 <= number <= len(pieces):
        raise Refused("teil_falsch", f"Teil 1 bis {len(pieces)} ist möglich.", teile=len(pieces))
    place = find_place(desk, ort) if str(ort).strip() else None  # before anything is changed
    piece = pieces[number - 1]
    if place:  # first, so that a Chrome that does not start leaves the clipboard as it was
        await asyncio.to_thread(desk.open_link or open_link, place["link"])
    copied = await asyncio.to_thread(desk.copy or copy, piece)
    calls = [w for w in ("@everyone", "@here") if w in piece]
    return {
        "gesendet": False,
        "text": piece,
        "zeichen": length(piece),
        "teil": number,
        "teile": len(pieces),
        "in_zwischenablage": copied,
        **({"geoeffnet": place["name"], "link": place["link"]} if place else {}),
        **({"achtung": f"{' und '.join(calls)} benachrichtigt viele Menschen."} if calls else {}),
        "hinweis": (
            "Der Text liegt in der Zwischenablage, der vorige Inhalt ist ersetzt. "
            if copied
            else "Die Zwischenablage war nicht erreichbar; den Text aus 'text' übernehmen. "
        )
        + "Einfügen und Senden macht der Mensch in Discord."
        + (f" Danach Teil {number + 1} holen." if number < len(pieces) else ""),
    }


@card("discord.grenzen", "Was bei Discord nicht geht und warum: lesen, senden, verwalten")
async def discord_limits(desk):
    return {
        "nicht_moeglich": [
            "Nachrichten, Mitglieder oder Server auslesen",
            "im Namen des Menschen senden, antworten, reagieren, beitreten oder verwalten",
            "Bedien-Schablone über Discord legen",
        ],
        "grund": "Discord verbietet veränderte Oberflächen, automatisierte Konten und "
        "automatisches Auslesen ohne schriftliche Zustimmung.",
        "quellen": [
            "https://discord.com/safety/platform-manipulation-policy-explainer",
            "https://discord.com/guidelines",
            "https://discord.com/terms",
        ],
        "stattdessen": "Discord öffnen, Texte bereitlegen, Dienststatus lesen. Kopiert der Mensch "
        "eine Nachricht in den Chat, lässt sich daraus eine Antwort vorbereiten.",
    }
