"""Resolve task phrases inside an identified product to an existing operation.

Only discovery uses this module. No extraction of names, paths, URLs or operands
into action arguments. A compound request is not permission for any of its steps.
"""

import re


def intent(raw, text):
    words = set(raw)
    if not words or words & {"whether", "falls", "sollte", "should", "would", "stattdessen"}:
        return None
    if words & {"marker", "markierung", "locator"} and words & {
        "drop",
        "place",
        "insert",
        "set",
        "add",
        "new",
        "create",
        "setze",
        "erstelle",
        "anlegen",
    }:
        return "macos.logic.live", "create_marker"
    if words & {"tab", "reiter", "registerkarte"}:
        if (
            words & {"current", "this", "aktuellen", "aktiven", "diesem", "diesen", "same"}
            and (re.search(r"https?://", text, re.I) or words & {"navigate", "navigiere"})
            and not words & {"new", "neuen", "close", "schliessen", "read", "lies", "find"}
        ):
            return "macos.safari", "navigate"
        if raw[-1:] == ["zu"] and words & {"mach", "mache", "kann", "darf"}:
            return "macos.safari", "close"
    if (
        words & {"album", "fotoalbum"}
        and words
        & {
            "put",
            "add",
            "legen",
            "lege",
            "fuege",
            "hinzufuegen",
        }
        and words & {"picture", "photo", "image", "bild", "foto"}
        and not words & {"new", "neu", "neues"}
    ):
        return "macos.photos", "album_add"
    if words & {"export", "exportiere", "exportieren", "exporting"} and any(
        w.endswith(("foto", "bild", "photo", "image")) for w in words
    ):
        return "macos.photos", "export"
    if (
        words & {"note", "notiz"}
        and words & {"create", "start", "new", "neu", "erstelle", "lege"}
        and (words & {"under", "folder", "ordner", "unter"})
    ):
        return "macos.notes", "create_in"
    if words & {"statt", "ersetze", "replace", "austauschen"} and (
        words & {"durch", "with", "jetzt", "nun"} and len(re.findall(r'["„“”«»]', text)) >= 4
    ):
        return "macos.notes", "edit"
    if (
        words & {"when", "wann", "zeitpunkt", "date", "datum"}
        and ({"check", "off"} <= words or words & {"completed", "erledigt", "abgehakt", "finished"})
        and not words & {"due", "faellig"}
    ):
        return "reminder", "completion date"
    if words & {
        "addiere",
        "addieren",
        "zusammenzaehlen",
        "plus",
        "summe",
        "sum",
        "add",
    } and not words & {
        "multiply",
        "divide",
        "minus",
        "subtract",
        "geteilt",
        "mal",
        "subtrahiere",
    }:
        return "windows.calculator", "add"
    if words & {"markier", "markiere", "markieren", "highlight", "reveal"}:
        return "windows.explorer", "reveal"
    if (
        ({"recycle", "bin"} <= words or "papierkorb" in words)
        and words
        & {
            "send",
            "move",
            "put",
            "verschiebe",
            "verschieben",
            "schicke",
            "werfen",
            "wirf",
        }
        and not words & {"from", "aus", "restore", "zurueck", "wiederherstellen", "leeren", "empty"}
    ):
        return "windows.explorer", "recycle"
    if (
        words & {"pixel", "px", "pixels"}
        and re.search(r"\d+\s*(?:x|×|mal|by)\s*\d+", text, re.I)
        and (
            words
            & {"resize", "bring", "bringe", "skaliere", "skalieren", "scale", "verkleinere", "set"}
        )
        and not words & {"crop", "zuschneiden", "schneide"}
    ):
        return "windows.paint", "resize"
    return None


def concept(route):
    if route.get("command") == "get":
        return route.get("class"), route.get("property")
    return route.get("adapter"), route.get("operation")
