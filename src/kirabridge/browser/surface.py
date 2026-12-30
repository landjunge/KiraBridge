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
        if hit and hit["art"] != known["art"]:
            hit = None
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
    share = overlap(card, live)
    return {
        "karte": card["id"],
        "version": card["version"],
        "passt": share >= FITS,
        "uebereinstimmung": round(share, 2),
        "fehlt": [e["id"] for e in card["elemente"] if e["id"] not in known][:20],
        "neu": [e["id"] for e in live if e["id"] not in there][:20],
        # Another width or scale moves things; the places of the live page count.
        "darstellung_anders": changed,
        "verschoben": len(moved),
    }


def unknown(reason: str) -> dict:
    # No stale origins, raw service payloads, window titles or process IDs in a refusal.
    return {"sicher": "unbekannt", "grund": reason}


_RECT = ("x", "y", "breite", "hoehe")
_BOUNDS = ("x", "y", "width", "height")
_CG = ("X", "Y", "Width", "Height")


def _number(value) -> bool:
    return type(value) in (float, int) and -(2**31) <= value < 2**31


def _rect(raw, *shapes) -> dict | None:
    if isinstance(raw, dict):
        for shape in shapes or (_RECT,):
            if raw.keys() == set(shape) and all(_number(raw[k]) for k in shape):
                result = dict(zip(_RECT, (raw[k] for k in shape), strict=True))
                if result["breite"] > 0 and result["hoehe"] > 0:
                    return result
    return None


def service_rows(frame: dict) -> list[dict]:
    """Accept an exact rectangle, a service row, windows.inspect or a complete window list."""
    if not isinstance(frame, dict):
        raise ValueError
    kinds = {"window", "windows", "bounds", "rect"} & frame.keys()
    if not kinds and _rect(frame, _RECT, _BOUNDS, _CG):
        return [frame]
    if len(kinds) != 1 or any(k in frame for k in (*_RECT, *_BOUNDS, *_CG)):
        raise ValueError
    if "windows" in frame:
        rows = frame["windows"]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError
    else:
        rows = [frame.get("window", frame)]
    if not all(
        isinstance(row, dict)
        and len({"bounds", "rect"} & row.keys()) == 1
        and not any(k in row for k in (*_RECT, *_BOUNDS, *_CG, "windows", "window"))
        for row in rows
    ):
        raise ValueError
    return rows


def _close(a: dict, b: dict) -> bool:
    return all(abs(a[k] - b[k]) <= 2 for k in _RECT)


def _inside(rect: dict, outer: dict) -> bool:
    return all(
        outer[k] - 2 <= rect[k] and rect[k] + rect[size] <= outer[k] + outer[size] + 2
        for k, size in (("x", "breite"), ("y", "hoehe"))
    )


def matches_window(view: dict, frame: dict | None, window: dict) -> bool:
    if frame is None:
        return True
    try:
        rows = service_rows(frame)
    except ValueError:
        return False
    if "windows" in frame and (
        frame.get("truncated") is not False
        or frame.get("offset", 0) != 0
        or frame.get("total", len(rows)) != len(rows)
    ):
        return False
    if rect := _rect(frame, _RECT, _BOUNDS, _CG):
        return not ("X" in frame and "nativ" in view) and _close(rect, window)
    if "nativ" in view:
        from kirabridge.platform_adapters.windows.windows import COORDINATE_SPACE, WindowIdentity

        if frame.get("coordinate_space", COORDINATE_SPACE) != COORDINATE_SPACE:
            return False
        candidates = [r for r in rows if r.get("foreground") is True]
        if len(candidates) != 1 or any("rect" not in row for row in rows):
            return False
        row = candidates[0]
        try:
            target = WindowIdentity.from_wire(row.get("target")).to_wire()
        except ValueError:
            return False
        return bool(
            row.get("class_name") == "Chrome_WidgetWin_1"
            and row.get("visible") is True
            and row.get("minimized") is False
            and row.get("coordinate_space", COORDINATE_SPACE) == COORDINATE_SPACE
            and (
                "maximized" not in row
                or "zustand" not in view["nativ"]
                or row["maximized"] is (view["nativ"]["zustand"] == "maximiert")
            )
            and target == view["nativ"].get("target")
            and (rect := _rect(row["rect"], _BOUNDS))
            and _close(rect, window)
        )
    # Chrome's windowId is not a CGWindowID. Use the visible normal-layer frame, require
    # uniqueness, and compare native generation fields only if available independently.
    if "coordinate_space" in frame or any("bounds" not in row for row in rows):
        return False
    candidates = [
        row
        for row in rows
        if row.get("on_screen") is True
        and type(row.get("layer")) is int
        and row["layer"] == 0
        and (bounds := _rect(row["bounds"], _CG, _BOUNDS))
        and _close(bounds, window)
    ]
    if len(candidates) != 1:
        return False
    row = candidates[0]
    identity = ("window_id", "owner_pid", "application_start")
    if not all(k in view for k in identity):
        # Chrome's extension IDs and CGWindowIDs are different namespaces.
        # Geometry alone cannot attribute a title-redacted frame to this browser.
        if row.get("owner_active") is not True or row.get("owner_bundle_id") not in {
            "com.google.Chrome",
            "com.google.Chrome.beta",
            "com.google.Chrome.dev",
            "com.google.Chrome.canary",
            "org.chromium.Chromium",
            "com.microsoft.edgemac",
            "com.brave.Browser",
        }:
            return False
    return bool(
        all(type(row.get(k)) is int and row[k] > 0 for k in ("window_id", "owner_pid"))
        and isinstance(row.get("application_start"), str)
        and row["application_start"].strip()
        and all(row[k] == view[k] for k in identity if k in view)
        and (
            not row.get("title")
            or not view.get("titel")
            or row["title"] in (view["titel"], view["titel"] + " - Google Chrome")
        )
    )


def _contains(rect: dict, point) -> bool:
    return all(
        rect[k] <= value < rect[k] + rect[size]
        for value, k, size in zip(point, ("x", "y"), ("breite", "hoehe"), strict=True)
    )


def check_layers(frame: dict, items: list[dict]) -> None:
    """CG window lists are sorted by ID, not depth. Only higher layers are known to be above."""
    covers = [
        rect
        for row in frame.get("windows", ())
        if row.get("on_screen") is True
        and type(row.get("layer")) is int
        and row["layer"] > 0
        and (rect := _rect(row.get("bounds"), _CG, _BOUNDS))
    ]
    for item in items:
        if "bildschirm" in item and any(_contains(r, item["bildschirm"]) for r in covers):
            del item["bildschirm"]
            item["sichtbar"] = False


def _display_matches(view: dict, frame: dict, scale: float) -> bool:
    """Chrome and Core Graphics use different display IDs. Compare their logical frames."""
    displays, screen = frame.get("displays"), view.get("bildschirm")
    if not isinstance(displays, list) or not isinstance(screen, dict):
        return False
    chrome = _rect({key: screen.get(key) for key in _RECT})
    if not chrome:
        return False
    matches = []
    for row in displays:
        rect = isinstance(row, dict) and _rect(row.get("bounds"), _BOUNDS, _CG)
        if not rect:
            return False
        if _close(rect, chrome):
            matches.append(row)
    if len(matches) != 1:
        return False
    backing = matches[0].get("backing_scale")
    return _number(backing) and 0 < backing <= 16 and abs(backing - scale) <= 0.01


def on_screen(view: dict, frame: dict | None = None) -> dict:
    """Map CSS to screen points or native Windows pixels. Recheck a supplied service frame."""
    if view.get("aktiv") is False or view.get("im_vordergrund") is False:
        return unknown("Der Tab oder das Fenster liegt im Hintergrund")
    if view.get("zustand") in ("minimized", "minimiert"):
        return unknown("Das Fenster ist minimiert")
    if not all(_number(view.get(k)) and view[k] > 0 for k in ("breite", "hoehe", "dpr")):
        return unknown("Die Seitengröße oder Skalierung fehlt")
    if "nativ" in view:
        return on_windows(view, frame)
    zoom, window = view.get("zoom"), _rect(view.get("fenster"))
    if not _number(zoom) or zoom <= 0 or not window or not _number(view["dpr"] / zoom):
        return unknown("Fenster oder Zoom nicht bekannt")
    if not matches_window(view, frame, window):
        return unknown("Window-Service und Chrome nennen kein eindeutiges gemeinsames Fenster")
    if frame and "displays" in frame and not _display_matches(view, frame, view["dpr"] / zoom):
        return unknown("Bildschirm oder Skalierung stimmen nicht mit dem Window Service überein")
    width, height = view["breite"] * zoom, view["hoehe"] * zoom
    x, y = window["x"], window["y"] + window["hoehe"] - height
    sure = "berechnet"
    if mouse := view.get("maus"):
        if (frame or "window" in mouse) and (
            mouse.get("window") != window or mouse.get("dpr") != view["dpr"]
        ):
            return unknown("Die Mausmessung gehört zu einem anderen Fensterrahmen")
        if not (
            all(_number(mouse.get(k)) for k in ("sx", "sy", "cx", "cy"))
            and 0 <= mouse["cx"] < view["breite"]
            and 0 <= mouse["cy"] < view["hoehe"]
            and all(mouse.get(k, view[k]) == view[k] for k in ("breite", "hoehe"))
        ):
            return unknown("Die Mausmessung passt nicht zur Seite")
        x, y, sure = mouse["sx"] - mouse["cx"] * zoom, mouse["sy"] - mouse["cy"] * zoom, "gemessen"
    elif abs(window["breite"] - width) > 2:
        return unknown("Neben der Seite liegt eine Leiste. Maus einmal über die Seite bewegen.")
    if not _inside({"x": x, "y": y, "breite": width, "hoehe": height}, window):
        return unknown("Die Seite liegt außerhalb des Fensters")
    return {
        "sicher": sure,
        "x": round(x, 1),
        "y": round(y, 1),
        "faktor": zoom,
        "pixel": round(view["dpr"] / zoom, 3),
        "einheit": "Punkte",
        "bildschirm": view.get("bildschirm"),
        "window_service": "stimmt überein" if frame else "nicht angegeben",
    }


def settled(view: dict) -> bool:
    """Windows and the page name the same size. Not so while a bar above the page comes or goes."""
    page, slack = (view.get("nativ") or {}).get("seite"), 2 * view["dpr"] + 1
    return not page or all(
        abs(page[k] - view[k] * view["dpr"]) <= slack for k in ("breite", "hoehe")
    )


def on_windows(view: dict, frame: dict | None) -> dict:
    """The same where Windows names the place of the page itself, in real pixels. Chrome's own
    numbers are in points there, scaled anew on every monitor."""
    if not (known := view["nativ"]) or known.get("vorn") is False:
        return unknown("Windows nennt kein eindeutiges Fenster im Vordergrund")
    window, page = _rect(known.get("fenster")), _rect(known.get("seite"))
    if not window or not page or known.get("zustand") == "minimiert":
        return unknown("Das Fenster ist minimiert oder nicht sichtbar")
    if not matches_window(view, frame, window):
        return unknown("Window-Service und Windows nennen kein eindeutiges gemeinsames Fenster")
    if not settled(view):
        return unknown("Die Seite ist auf dem Bildschirm anders groß als gemeldet")
    if "fenster" in view or "zoom" in view:
        zoom, chrome = view.get("zoom"), _rect(view.get("fenster"))
        if not _number(zoom) or zoom <= 0 or ("fenster" in view and not chrome):
            return unknown("Chrome nennt keine gültige Skalierung")
        # Only scale lengths. Monitor origins do not share a global scale under mixed DPI.
        scale = view["dpr"] / zoom
        # A maximized window may have an invisible resize border outside the client area.
        sizes = [window]
        if known.get("zustand") == "maximiert" and (client := _rect(known.get("innen"))):
            sizes.append(client)
        if not _number(scale) or (
            chrome
            and not any(
                all(abs(chrome[k] * scale - size[k]) <= 2 * scale + 1 for k in ("breite", "hoehe"))
                for size in sizes
            )
        ):
            return unknown("Fenstergröße, Zoom und Windows-Skalierung widersprechen sich")
    if "innen" in known and (not (client := _rect(known["innen"])) or not _inside(client, window)):
        return unknown("Der Seitenbereich passt nicht zum Fenster")
    sure, y, inside = "gemessen", page["y"], known.get("innen")
    if (
        inside
        and page["y"] <= inside["y"]
        and inside["hoehe"] - page["hoehe"] > 2 * view["dpr"] + 1
    ):
        # Chrome at times names a page of the right size at the very top, where its tabs are.
        if abs(inside["breite"] - page["breite"]) > 2:
            return unknown("Chrome nennt Windows eine falsche Lage der Seite")
        sure, y = "berechnet", inside["y"] + inside["hoehe"] - page["hoehe"]
    if not _inside({**page, "y": y}, inside or window):
        return unknown("Die Seite liegt außerhalb des Fensters")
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
    visible = (
        entry.get("frei") is True
        and entry.get("bedienbar") is not False
        and not entry.get("gesperrt")
        and not entry.get("teilweise")
        and not entry.get("verdeckt")
        and entry.get("im_bild", True) is True
        and width > 0
        and height > 0
        and 0 <= middle[0] < view["breite"] - view.get("seitenleiste", 0)
        and 0 <= middle[1] < view["hoehe"]
    )
    result = {"id": entry["id"], "kennung": entry["kennung"], "sichtbar": visible}
    if not visible and entry.get("grund"):
        result["grund"] = entry["grund"]
    elif entry.get("teilweise"):
        result["grund"] = "teilweise_sichtbar"
    result["seite"] = [round(v, 1) for v in middle]
    # The same place as in a map: in shares of the visible area, whatever its size is now.
    result["rechteck"] = entry["relativ"]
    if (
        visible
        and not entry.get("in_jeder_zeile")
        and not entry.get("gesperrt")
        and screen["sicher"] in ("berechnet", "gemessen")
    ):
        spot = (
            screen["x"] + middle[0] * screen["faktor"],
            screen["y"] + middle[1] * screen["faktor"],
        )
        display = view.get("bildschirm") or {}
        if "nativ" not in view and all(k in display for k in _RECT):
            if not _contains(display, spot):
                return result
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
