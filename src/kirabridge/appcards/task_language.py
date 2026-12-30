"""Resolve task phrases inside an identified product to an existing operation.

Only discovery uses this module. No extraction of names, paths, URLs or operands
into action arguments. A compound request is not permission for any of its steps.
"""

import re

REVEAL = {"markier", "markiere", "markieren", "highlight", "reveal"}


def location_and_highlight(tokens):
    """Showing a file and highlighting that same file is one Explorer operation."""
    return bool(
        re.fullmatch(
            r"(?:please )?show (?:me )?(?:where )?(?:the |my |this )?(?:file|document)"
            r"(?: is)?(?: in (?:windows )?explorer)? and (?:highlight|select) it",
            " ".join(tokens),
        )
    )


def calculator_phrase(raw, terms, text, fallback):
    """Resolve German grammar before filler removal. An empty tuple means ambiguity."""
    words = set(raw)
    # "mal" is conversational filler except between numeric operands. The card
    # takes exactly two numbers. Ignore decimal separators, never a third operand.
    if "mal" in words and re.search(r"\d\s+mal\s+\d", text, re.I):
        if (
            len(re.findall(r"\d+(?:[.,]\d+)?", text)) != 2
            or any(not t.isdecimal() and t not in {"viel", "ergibt", "macht"} for t in terms)
            or re.search(r"[+*/×÷=]", text)
        ):
            return ()
        return "windows.calculator", "multiply"
    # The separable verb abziehen requires a source and its final particle.
    if words & {"zieh", "ziehe", "ziehen"} and words & {"von", "vom"} and "ab" in words:
        if (
            raw[-1] != "ab"
            or words & {"und", "and", "dann", "then", "plus", "minus", "geteilt"}
            or len(re.findall(r"\d+(?:[.,]\d+)?", text)) > 2
            or re.search(r"[+*/×÷=]", text)
        ):
            return ()
        return "windows.calculator", "subtract"
    return fallback


def intent(raw, text):
    words = set(raw)
    if not words or words & {"whether", "falls", "sollte", "should", "would", "stattdessen"}:
        return None
    # A title or a destination is an operand, never an action argument here.
    # Only use these shortcuts for a single operation in a scoped product.
    if not words & {
        "delete",
        "remove",
        "loesche",
        "loeschen",
        "rename",
        "umbenennen",
        "und",
        "and",
        "then",
        "dann",
        "or",
        "oder",
    }:
        if words & {"etikett", "etikettennummer", "etikettenindex", "label", "labelindex"}:
            folders = bool(words & {"ordner", "folder", "verzeichnis"})
            files = bool(words & {"datei", "file"})
            if (
                folders != files
                and words
                & {
                    "lies",
                    "welche",
                    "welchen",
                    "what",
                    "read",
                    "show",
                    "zeige",
                    "zeig",
                    "auslesen",
                    "which",
                }
                and not words
                & {"setzen", "setze", "set", "change", "aendere", "aendern", "soll", "should"}
            ):
                return ("folder" if folders else "file"), "label index"
        if not words & {
            "show",
            "read",
            "zeige",
            "zeig",
            "lies",
            "list",
            "find",
            "suche",
            "which",
            "welche",
            "where",
            "wo",
            "ist",
            "is",
            "does",
            "open",
            "oeffne",
            "oeffnen",
            "search",
            "export",
            "exportiere",
        }:
            if words & {"note", "notiz"} and not words & {
                "erstelle",
                "anlegen",
                "create",
                "new",
                "neue",
                "an",
            }:
                if (
                    (
                        words & {"move", "verschiebe", "verschieben", "ablegen", "leg", "lege"}
                        or re.search(r"\bfile (?:this |the |my )?note\b", text, re.I)
                    )
                    and (
                        words
                        & {"nach", "into", "under", "ordner", "folder", "verschieben", "verschiebe"}
                    )
                    and not words & {"copy", "kopiere", "duplicate", "export", "replace", "ersetze"}
                ):
                    return "macos.notes", "move"
                # "Replace all occurrences of A" requests a passage edit, not a rewrite.
                if (
                    words & {"replace", "ersetze", "ersetzen"}
                    and re.search(
                        r"\b(?:(?:kompletten|gesamten|ganzen) (?:notiz)?(?:text|inhalt)|"
                        r"(?:entire|whole|all(?: the)?) (?:note )?(?:text|body|contents?))\b",
                        text,
                        re.I,
                    )
                    and len(re.findall(r'["„“”«»]', text)) < 4
                ):
                    return "macos.notes", "replace"
            if (
                words & {"backup", "sicherungskopie", "sicherheitskopie"}
                and words & {"copy", "make", "anlegen", "erstelle", "create", "kopiere"}
                and not words
                & {
                    "move",
                    "verschiebe",
                    "restore",
                    "wiederherstellen",
                    "directory",
                    "folderbackup",
                    "komprimiere",
                    "compress",
                    "zip",
                    "archive",
                }
            ):
                if words & {"file", "datei", "dokument", "document", "spreadsheet", "tabelle"}:
                    return "windows.explorer", "copy"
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
    if words & REVEAL:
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


_SEQUENCE = re.compile(
    r"(?:[;,.:!?]?\s+\b(?:(?:und|and)\s+)?"
    r"(?:dann|danach|anschließend|anschliessend|zum schluss|als nächstes|"
    r"then|after that|finally)\b[:,]?\s+|;\s+|"
    r"[,;.!?]\s+next(?:[:,]\s+|\s+(?=show|list|create|open|rename|"
    r"move|copy|read|check|find|duplicate)\b))",
    re.I,
)
_NUMBER = re.compile(r"(?m)^[ \t]*(\d{1,4})[.)][ \t]+")
_INFIX = re.compile(
    r"(?:,\s*|\s+und\s+)(?P<verb>benenn(?:e)?|zeig(?:e)?|lies|öffne|kopiere|"
    r"erstelle|verschiebe|speichere|liste|prüfe|suche|dupliziere)\s+"
    r"(?P<object>(?:(?:mir|sie|ihn|es|diese|diesen|das)\s+){0,2})"
    r"(?:dann|danach|anschließend|anschliessend)\s+",
    re.I,
)


def clauses(query):
    """Split only explicit sequencing. Keep ordinary names like 'next tab' intact."""
    if _NUMBER.match(query):
        rows = _NUMBER.split(query)
        if len(rows) >= 5:
            if [int(n) for n in rows[1::2]] != list(range(1, len(rows) // 2 + 1)):
                return ["", ""]
            return [s.strip() for s in rows[2::2]]
    query = _INFIX.sub(r"; \g<verb> \g<object>", query)
    parts = _SEQUENCE.split(query)
    if len(parts) > 1:
        parts[0] = re.sub(
            r"^\s*(?:first|zuerst|zunächst|zunaechst)[:,]?\s+", "", parts[0], flags=re.I
        )
    return parts
