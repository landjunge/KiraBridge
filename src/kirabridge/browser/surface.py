"""Maps of what can be operated on one state of a surface: a web page now, a program window later.

A map (`kb-surface/1`) is the layout an App Atlas layer refers to. It keeps for each control a
stable id, its name, its meaning and its place relative to the visible area. It keeps no values and
no text from lists. A place in a map is for comparing and for showing; it is never clicked. What is
operated is found afresh on the live page every time."""

import json
import re
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from .store import Refused, fold, now

FORMAT = "kb-surface/1"
SAME = 0.6  # this share of common controls makes it the same state in a new version
FITS = 0.85


def slug(text: str) -> str:
    plain = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]+", "-", fold(plain)).strip("-")[:48].strip("-") or "ohne-namen"


def private(name: str) -> bool:
    return bool(re.search(r"@|\d{5,}|(?:\+49|\b0\d)[\d /-]{6,}", name))


def state_of(url: str) -> str:
    """The kind of page, without numbers or anything else that names one ad or person."""
    parts = [p for p in urlsplit(url).path.split("/") if p]
    first = re.sub(r"\.html$", "", parts[0]) if parts else "start"
    deeper = "-einzeln" if len(parts) > 1 else ""
    return slug(re.sub(r"\d{4,}", "", first)) + deeper


# What a control inside a row may be called in a map. Anything else there can be the title of an
# ad, a search text or the name of a person.
IN_ROWS = re.compile(
    r"\b(reservierung aufheben|zur merkliste hinzufügen|als verkauft markieren|bearbeiten|löschen"
    r"|deaktivieren|aktivieren|reservieren|verlängern|hochschieben|öffnen|anzeigen|ansehen|teilen"
    r"|merken|melden|antworten|optionen|mehr|auswählen|schließen|entfernen)\b",
    re.IGNORECASE,
)


def names_one(target: str) -> bool:
    """Whether a link leads to one ad, person or search instead of a part of the site."""
    parts = urlsplit(target)
    # Numbers name one ad or person, /k0 a search; /c12 is a category of the site.
    return bool(
        re.search(r"\d{4,}|anzeige/|/k\d", parts.path)
        or re.search(r"(keywords|userid|adid)=", parts.query, re.IGNORECASE)
    )


def public_name(row: dict, alike: int) -> str | None:
    """The name if it surely belongs to the page; "" if only the control does; None for neither."""
    name = row["name"]
    if private(name):
        return ""
    if row.get("hier"):
        return name
    if row["art"] == "link" and names_one(row.get("ziel", "")):
        return None if not (row["in_zeile"] and IN_ROWS.search(name)) else IN_ROWS.findall(name)[-1]
    if row.get("rahmen"):
        return name
    if row["in_zeile"]:
        if alike > 1 and row["art"] != "link":
            return name
        words = IN_ROWS.findall(name)
        return words[-1] if words else None if row["art"] == "link" else ""
    return name


def controls(rows: list[dict], view: dict, meaning, releases) -> list[dict]:
    """The rows of the overlay as entries of a map. Rows of a list count once, unnamed."""
    result, used = [], set()
    width, height = view["breite"], view["hoehe"]
    count = Counter((r["art"], r["name"]) for r in rows if r["in_zeile"])
    for row in rows:
        name = public_name(row, count[row["art"], row["name"]])
        if name is None:
            continue
        each = row["in_zeile"] and not (row.get("rahmen") or row.get("hier"))
        key = f"{row['art']}.{slug(name or row['html'])}"
        if each:
            key = "zeile." + key
            if key in used:
                continue
        elif key in used and row["gruppe"] and not private(row["gruppe"]):
            key = f"{key}.{slug(row['gruppe'])}"
        base, n = key, 2
        while key in used:
            key, n = f"{base}-{n}", n + 1
        used.add(key)
        about = {"art": row["art"], "name": row["name"]}
        entry = {
            "id": key,
            "art": row["art"],
            "name": name,
            "funktion": meaning(name),
            "wirkung": "freigabe" if releases(about) else "bedienen",
            "relativ": [
                round(row["x"] / width, 4),
                round(row["y"] / height, 4),
                round(row["breite"] / width, 4),
                round(row["hoehe"] / height, 4),
            ],
            "kennung": row["kennung"],
            "frei": row["frei"],
        }
        if row["html"] and not private(row["html"]):
            entry["html"] = row["html"]
        if row["fest"]:
            entry["fest"] = True
        if each:
            entry["in_jeder_zeile"] = True
        result.append(entry)
    return result


def pairs(card: dict, live: list[dict]) -> list[tuple[dict, dict]]:
    """Which control of the map is which on the page: by id, else by its name in the code."""
    ids = {e["id"]: e for e in live}
    coded = {}
    for entry in live:
        if "html" in entry:
            coded.setdefault((entry["art"], entry["html"]), []).append(entry)
    result, taken = [], set()
    for known in card["elemente"]:
        hit = ids.get(known["id"])
        if not hit and "html" in known:
            same = coded.get((known["art"], known["html"]), [])
            hit = same[0] if len(same) == 1 else None
        if hit and hit["id"] not in taken:
            taken.add(hit["id"])
            result.append((known, hit))
    return result


def overlap(card: dict, live: list[dict]) -> float:
    return len(pairs(card, live)) / max(1, len(card["elemente"]), len(live))


def layout(view: dict) -> dict:
    """What a place in a map depends on."""
    return {
        "breite": view["breite"],
        "hoehe": view["hoehe"],
        "dpr": round(view["dpr"], 3),
        "zoom": view.get("zoom"),
        "bildschirm": (view.get("bildschirm") or {}).get("id"),
    }


def compare(card: dict, live: list[dict], view: dict) -> dict:
    found = pairs(card, live)
    known, there = {k["id"] for k, _ in found}, {e["id"] for _, e in found}
    changed = [k for k, v in layout(view).items() if card["darstellung"].get(k) != v]
    moved = [
        k["id"]
        for k, e in found
        if not k.get("in_jeder_zeile")
        and max(abs(a - b) for a, b in zip(k["relativ"], e["relativ"], strict=True)) > 0.02
    ]
    share = round(overlap(card, live), 2)
    return {
        "karte": card["id"],
        "version": card["version"],
        "passt": share >= FITS,
        "uebereinstimmung": share,
        "fehlt": [e["id"] for e in card["elemente"] if e["id"] not in known][:20],
        "neu": [e["id"] for e in live if e["id"] not in there][:20],
        # Another width or scale moves things; the places of the live page count.
        "darstellung_anders": changed,
        "verschoben": len(moved),
    }


def on_screen(view: dict, frame: dict | None = None) -> dict:
    """How a place in the page becomes a place on the screen, and how sure that is.

    Screen places are in the points the system uses for windows; ``pixel`` is what one of them
    is in physical pixels. A frame of the window service, if given, has to agree."""
    if view.get("aktiv") is False:
        return {"sicher": "unbekannt", "grund": "Der Tab liegt hinter einem anderen"}
    if view.get("zustand") == "minimized":
        return {"sicher": "unbekannt", "grund": "Das Fenster ist minimiert"}
    if "nativ" in view:
        return on_windows(view, frame)
    zoom, window = view.get("zoom"), view.get("fenster")
    if not zoom or not window:
        return {"sicher": "unbekannt", "grund": "Fenster nicht bekannt"}
    if frame and max(abs(frame[k] - window[k]) for k in ("x", "y", "breite", "hoehe")) > 2:
        return {
            "sicher": "unbekannt",
            "grund": "Window-Service und Chrome nennen verschiedene Fenster",
            "chrome": window,
            "window_service": frame,
        }
    side = window["breite"] - view["breite"] * zoom
    x, y = window["x"], window["y"] + window["hoehe"] - view["hoehe"] * zoom
    sure = "berechnet" if abs(side) <= 2 else "unbekannt"
    if mouse := view.get("maus"):
        # Seen while the person moved the pointer: no assumption about bars and panels.
        x, y, sure = mouse["sx"] - mouse["cx"] * zoom, mouse["sy"] - mouse["cy"] * zoom, "gemessen"
    result = {
        "sicher": sure,
        "x": round(x, 1),
        "y": round(y, 1),
        "faktor": zoom,
        "pixel": round(view["dpr"] / zoom, 3),
        "bildschirm": view.get("bildschirm"),
        "window_service": "stimmt überein" if frame else "nicht angegeben",
    }
    if sure == "unbekannt":
        result["grund"] = "Neben der Seite liegt eine Leiste. Maus einmal über die Seite bewegen."
    return result


def settled(view: dict) -> bool:
    """Windows and the page name the same size. Not so while a bar above the page comes or goes."""
    page, slack = (view.get("nativ") or {}).get("seite"), 2 * view["dpr"] + 1
    return not page or all(
        abs(page[k] - view[k] * view["dpr"]) <= slack for k in ("breite", "hoehe")
    )


def on_windows(view: dict, frame: dict | None) -> dict:
    """The same where Windows names the place of the page itself, in real pixels. Chrome's own
    numbers are in points there, scaled anew on every monitor."""
    unknown = {"sicher": "unbekannt"}
    if not (known := view["nativ"]):
        return {**unknown, "grund": "Windows nennt kein eindeutiges Fenster zu dieser Seite"}
    window, page = known["fenster"], known["seite"]
    if not page:
        return {**unknown, "grund": "Das Fenster ist minimiert"}
    if frame and max(abs(frame[k] - window[k]) for k in ("x", "y", "breite", "hoehe")) > 2:
        return {
            **unknown,
            "grund": "Window-Service und Windows nennen verschiedene Fenster",
            "windows": window,
            "window_service": frame,
        }
    if not settled(view):
        return {
            **unknown,
            "grund": "Die Seite ist auf dem Bildschirm anders groß als gemeldet",
            "windows": page,
            "seite": [view["breite"], view["hoehe"], view["dpr"]],
        }
    sure, y, inside = "gemessen", page["y"], known.get("innen")
    if (
        inside
        and page["y"] <= inside["y"]
        and inside["hoehe"] - page["hoehe"] > 2 * view["dpr"] + 1
    ):
        # Chrome at times names a page of the right size at the very top, where its tabs are.
        if abs(inside["breite"] - page["breite"]) > 2:
            return {**unknown, "grund": "Chrome nennt Windows eine falsche Lage der Seite"}
        sure, y = "berechnet", inside["y"] + inside["hoehe"] - page["hoehe"]
    return {
        "sicher": sure,
        "x": page["x"],
        "y": y,
        "faktor": round(view["dpr"], 4),
        "pixel": 1,
        "einheit": "Bildschirmpixel",
        "bildschirm": view.get("bildschirm"),
        "window_service": "stimmt überein" if frame else "nicht angegeben",
    }


def place(entry: dict, view: dict, screen: dict) -> dict:
    """The live place of one control in the page and, when known, on the screen (its middle)."""
    x, y, width, height = entry["relativ"]
    left, top = x * view["breite"], y * view["hoehe"]
    if not entry.get("fest"):
        left, top = left - view["scroll_x"], top - view["scroll_y"]
    middle = (left + width * view["breite"] / 2, top + height * view["hoehe"] / 2)
    result = {"id": entry["id"], "kennung": entry["kennung"], "sichtbar": entry["frei"]}
    result["seite"] = [round(v, 1) for v in middle]
    # The same place as in a map: in shares of the visible area, whatever its size is now.
    result["rechteck"] = entry["relativ"]
    if entry["frei"] and screen["sicher"] != "unbekannt":
        spot = (
            screen["x"] + middle[0] * screen["faktor"],
            screen["y"] + middle[1] * screen["faktor"],
        )
        result["bildschirm"] = [round(v, 1) for v in spot]
    return result


class Maps:
    """One folder per surface, one file per state, older versions kept beside it."""

    def __init__(self, folder: Path, app: str, name: str):
        self.folder, self.app, self.name = folder / slug(app), app, name

    def all(self) -> list[dict]:
        if not self.folder.exists():
            return []
        files = [p for p in sorted(self.folder.glob("*.json")) if ".v" not in p.stem]
        return [json.loads(p.read_text("utf-8")) for p in files]

    def get(self, key: str) -> dict:
        for card in self.all():
            if card["id"] == key:
                return card
        raise Refused(
            "nicht_gefunden", f"Karte {key} gibt es nicht.", vorhanden=[c["id"] for c in self.all()]
        )

    def best(self, state: str, live: list[dict]) -> dict | None:
        cards = [c for c in self.all() if c["zustand"] == state]
        return max(cards, key=lambda c: overlap(c, live), default=None)

    def save(self, card: dict) -> None:
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = self.folder / f"{card['id']}.json"
        if path.exists():
            old = json.loads(path.read_text("utf-8"))
            path.replace(self.folder / f"{card['id']}.v{old['version']}.json")
        path.write_text(json.dumps(card, ensure_ascii=False, indent=1), "utf-8")

    def learn(self, state: str, live: list[dict], view: dict) -> tuple[dict, str]:
        """The map of this state: as it was, in a new version, or new."""
        old = self.best(state, live)
        share = overlap(old, live) if old else 0
        if old and share >= FITS and compare(old, live, view)["passt"]:
            fresh = [e for e in compare(old, live, view)["neu"]]
            if not fresh and not compare(old, live, view)["fehlt"]:
                return old, "unveraendert"
        entries = [{k: v for k, v in e.items() if k not in ("kennung", "frei")} for e in live]
        if old and share >= SAME:
            named = {e["id"]: k for k, e in pairs(old, live) if k.get("benannt")}
            for entry in entries:
                if known := named.get(entry["id"]):
                    entry.update(funktion=known["funktion"], benannt=known["benannt"])
            key, version, outcome = old["id"], old["version"] + 1, "neue_version"
        else:
            taken = {c["id"] for c in self.all()}
            key, n = state, 2
            while key in taken:
                key, n = f"{state}-{n}", n + 1
            version, outcome = 1, "neu"
        card = {
            "format": FORMAT,
            "id": key,
            "version": version,
            "flaeche": {"art": "website", "id": self.app, "name": self.name},
            "zustand": state,
            "darstellung": layout(view),
            "erfasst": now(),
            "elemente": entries,
        }
        self.save(card)
        return card, outcome

    def name_control(self, key: str, element: str, meaning: str) -> dict:
        card = self.get(key)
        for entry in card["elemente"]:
            if entry["id"] == element:
                entry.update(funktion=meaning, benannt=now())
                card["version"] += 1
                self.save(card)
                return entry
        near = [e["id"] for e in card["elemente"] if slug(element)[:5] in e["id"]]
        raise Refused(
            "nicht_gefunden",
            f"{element} steht nicht in {key}.",
            vorhanden=(near or [e["id"] for e in card["elemente"]])[:40],
        )
