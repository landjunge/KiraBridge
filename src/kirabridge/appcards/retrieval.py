"""Read-only, device-local German/English lookup. No command construction or dispatch."""

import math
import re
from collections import defaultdict

from . import runtime, search, surfaces, task_language

# Expressions are attached to a meaning, never learned from a caller's query.
_GROUPS = (
    "size groesse bytes byte dateigroesse big large filesize",
    "name dateiname filename",
    "unread ungelesen ungelesene ungelesenen",
    "mail mails messages emails nachrichten",
    "anhangen anhaengen anfuegen append ergaenzen ergaenze ergaenz erweitern erweitere",
    "absatz text paragraph zeile passage",
    "bpm tempo geschwindigkeit",
    "offen offene geoeffnete geoeffneten offenen open opened",
    "session projekt project projekts",
    "gesamtanzahl anzahl count number",
    "markieren highlight reveal select auswaehlen",
    "video film song media medium medien",
    "dreh drehe drehen rotate rotation",
    "spiegeln spiegel mirror flip",
    "ausschnitt bildausschnitt crop zuschneiden schneide schneiden",
    "horizontal waagerecht horizontally",
    "rechts right clockwise uhrzeigersinn",
    "complete erledigt completed abgehakt",
    "speichern sichere save sichern ablegen",
    "dokument document dokumente documents",
    "betreff betreffzeile subject",
    "startdate anfangszeit startzeit beginn start",
    "ende endzeit end",
    "drucken print",
    "zahl zahlen number numbers",
    "dateipfad pfad path",
    "tracklist spurliste tracks spuren",
    "physical belegte belegter platz speicherplatz disk",
    "erstellungsdatum creation erstellt angelegt created",
    "aenderungsdatum modification zuletzt geaendert modified changed",
    "extension endung erweiterung dateiendung suffix",
    "sperre locked gesperrt schreibgeschuetzt",
    "lesen read auslesen abrufen anzeigen zeigen show get",
    "loeschen loesche loesch entfernen entferne delete remove recycle papierkorb",
    "anlegen erstellen erstelle erzeugen create make new neu hinzufuegen add",
    "rename umbenennen umbenenne",
    "verschieben verschiebe move verlegen",
    "duplizieren dupliziere duplizier kopieren kopiere duplicate copy",
    "bearbeiten edit aendern aendere setzen set change aktualisieren",
    "suchen suche durchsuchen search finde finden find suchbegriff stichwort",
    "verzeichnis ordner folder directory ordnern folders",
    "datei dateien file files",
    "inhalt inhaltstext text contents plaintext",
    "notiz note notes notizen",
    "termin termine ereignis event appointment",
    "kalender calendar",
    "ende endet end ending",
    "beginn beginnt start startet beginning anfang",
    "ort standort location treffpunkt",
    "faellig faelligkeit due faelligkeitsdatum",
    "erledigt erledigen completed abgeschlossen fertig done",
    "erinnerungen erinnerung reminder reminders aufgabe",
    "kontakte kontakt contacts contact person",
    "geburtstag geburtsdatum birthday",
    "playlist wiedergabeliste",
    "dauer duration laufzeit lang long laenge length",
    "spur spuren tracks track",
    "webseite seite website page",
    "adresse url link webadresse",
    "tab tabs reiter registerkarte",
    "liste list auflisten listen anzeigen aufzaehlen",
    "fenster window",
    "bild image picture foto photo",
    "zuschneiden crop ausschneiden",
    "skalieren resize groesse bildgroesse",
    "wurzel quadratwurzel root",
    "komprimieren packen zip compress archive",
    "entpacken extrahieren entpacke extract unzip",
    "oeffnen oeffne open",
    "schliessen schliesse close",
    "umwandeln konvertieren convert konvertiere wandle",
    "foto bild bitmap image picture photo fotografie grafik",
    "unterverzeichnis unterordner subfolder subfolders ordner verzeichnis directory folder",
    "termin besprechung meeting veranstaltung event termine appointment",
    "erneuern ersetzen ersetze austauschen replace overwrite ueberschreiben",
    "standort location ort veranstaltungsort treffpunkt",
    "aenderungen ungespeichert ungesichert geaendert unsaved modified changes edits",
    "space platz speicherplatz size groesse datenmenge",
    "spieldauer laufzeit duration dauer laenge",
    "ganztags ganztaegig allday",
    "rueckgaengig zuruecksetzen wiederherstellen undo revert restore",
    "bearbeitungen veraenderungen bearbeitung edits adjustments",
    "movie video film clip",
    "eingangspostfach inbox posteingang mailbox postfach",
    "absender sender von",
    "entwurf draft entwuerfe",
    "empfaenger recipient addressee",
    "betreffzeile subject betreff",
    "markiere markieren kennzeichnen flag flagged",
    "favorit favoriten favorite favorites favourite",
    "spur spuren tracks kanal channel track",
    "stumm mute stummschalten muten",
    "lautstaerke volume pegel level",
    "summe plus add addieren zusammenrechnen",
    "subtract differenz minus subtrahieren abziehen",
    "geteilt teilen division divide dividieren divided",
    "mal multiplizieren produkt multiply times",
    "square quadrat quadrieren hochzwei",
    "inverse kehrwert reciprocal",
    "senkrecht vertical vertically vertikal",
    "links left counterclockwise",
    "speichern speichere save sichern sichere exportieren export",
    "abmessungen dimensionen dimensions aufloesung resolution",
    "hoehe height hoch",
    "breite width breit",
    "hochladen import importieren importiere einlesen",
    "spalten columns",
    "kommentar comments comment",
    "anhang attachment attachments anhaenge beilagen beilage enclosure enclosures",
    "umbenennen rename benennen",
    "geschlossen schliessen schliess close",
    "aktualisieren update veraendern change modify aendern",
    "anlegen erstellen erstelle anfertigen erzeuge create new neu",
    "oeffne oeffnen aufrufen open launch",
    "oeffne aufmachen",
    "passwort kennwort password passwortschutz protected passwortgeschuetzt",
    "name namen bezeichnung",
    "vollstaendiger pfad speicherort path filepath",
    "termins termin ereignisses event",
    "beruf berufsbezeichnung jobtitel job position taetigkeit",
    "neue neues neuen neuer neu new create erstellen",
    "writable bearbeitbar aenderbar schreibbar",
    "lies lesen read",
    "wiederholung wiederholt regelmaessig recurrence recurring repeat repeats",
    "zusaetzlich teilen geteilt freigabe shared sharing",
    "color colour farbe green red blue yellow orange gruen rot gelb blau",
    "signatur signature unterschrift",
    "favoriten favourites favorites favourite favorite favorit",
    "missing fehlen fehlende fehlt vermisst nichtgefunden",
    "suchen suche such find search durchsuchen lokalisieren",
    "say inhalt steht content read lesen",
    "multiply pro jeweils je",
    "spiegel spiegle flip spiegeln mirror",
    "horizontal waagrecht waagerecht",
    "drehen drehe rotate rotieren rotation turn",
    "activate select switch aktivieren aktiviere wechseln wechsle",
    "counterclockwise anticlockwise links left",
    "abtastrate abtastfrequenz samplerate samplingrate sampling khz kilohertz hz hertz",
    "grad degree degrees",
    "zeichnung drawing bild image picture",
    "ersetze ersetzen aendern schreiben replace set write",
    "erzeugt angelegt erstellt creation created",
    "kopie duplikat kopieren copy duplicate",
    "oeffne oeffnen open",
    "divide split division evenly teilen aufteilen",
    "multiply times multiplizieren mal jeweils",
    "lock locked schuetzen sperren sperre gesperrt",
    "verschieben verschieb verlege move reschedule",
    "priority prioritaet dringlichkeit wichtigkeit",
    "nickname spitzname spitznamen rufname",
    "seconds sekunden minuten laufzeit dauer duration",
    "resize verkleinern vergroessern verkleinere shrink enlarge skalieren skaliere",
    "subtract abziehen wegnehmen subtrahieren",
    "seiteninhalt webseite website page",
    "webseite inhalt site text webpage",
    "file datei dokument files dateien",
    "verfasser autor author",
    "zustand status state",
    "link adresse webadresse url",
    "kontakt kontakte addressbook adressbuch person",
    "duplizieren kopieren kopie kopiere duplicate copy",
    "dateityp typ type format",
    "lesen ausgeben anzeigen zeige anzeigen show report",
    "zeigen ansehen show anzeigen anzeigen lassen auflisten list",
)
_ALIASES = defaultdict(set)
for _group in _GROUPS:
    for _term in _group.split():
        _ALIASES[_term].update(_group.split())

_APPS = {
    "com.apple.notes": ("Notizen", "Notes"),
    "com.apple.ical": ("Kalender", "Calendar"),
    "com.apple.reminders": ("Erinnerungen", "Reminders"),
    "com.apple.addressbook": ("Kontakte", "Contacts"),
    "com.apple.music": ("Musik", "Music"),
    "com.apple.photos": ("Fotos", "Photos"),
    "com.apple.logic10": ("Logic", "Logic Pro"),
    "com.apple.preview": ("Vorschau", "Preview"),
    "com.apple.quicktimeplayerx": ("QuickTime",),
    "com.apple.systempreferences": ("Systemeinstellungen", "System Settings"),
    "microsoft.windowscalculator": ("Rechner", "Taschenrechner", "Calculator"),
    "microsoft.windowsnotepad": ("Editor", "Notepad"),
    "microsoft.windows.explorer": ("Explorer", "Datei Explorer", "File Explorer"),
    "microsoft.paint": ("Paint",),
}

_NEGATED = set(
    "nicht nichts nie niemals keinesfalls kein keinen keine keinem keiner keines ohne "
    "never not no nothing neither without dont don cannot avoid".split()
)
_FILLERS = set(
    "ich wir mich uns moechte will haette gern gerne soll wuerde kann koenntest bitte "
    "mein meine meinen meiner einem eines fuer welche welcher welches was wann wo ob "
    "ist sind hat wird mir mal dort dann hier diesen diese dieser dieses sie zum "
    "please my me i want you can could would like tell how what when where which does are "
    "of this that much about do an aus als und and this it its just as "
    "einem diesem meiner alle all gerade derzeit aktuell aktuelle aktuellen nur "
    "total bereits already marked vorhandene bestehende existing rechne berechne "
    "calculate what whats diesem derzeitig mittleren derzeitigem gespeicherte "
    "gespeicherten gespeichertes stored saved dort gibt aus "
    "meinem noch neuem folgenden ausgewaehlten ausgewaehlte aktuelles "
    "bisherigen bisherigen bisherige vorhandenen meinen ausgewaehltes "
    "derzeitigen neuen durch ihn ihren von jetzt bitte gerade eigentlich "
    "need selected current currently these its that take up into for to if using "
    "kannst du wuerdest koennen koenntet lass laesst sich gerne gerne einmal".split()
)
_READ = {"zeig", "zeige", "lesen", "read", "show", "ermitteln", "abfragen", "auslesen"}
_RENAME = {"umbenennen", "rename", "umbenenne"}
_CHANGE = {"aendern", "aendere", "bearbeiten", "edit", "change", "set", "setzen"}
_DELETE = _ALIASES["loeschen"]
_CREATE = _ALIASES["anlegen"]
_MUTATE = _RENAME | _DELETE | _CHANGE | _CREATE | _ALIASES["verschieben"] | _ALIASES["kopieren"]
_FRAME = {"zeig", "zeige", "mir", "bitte", "please", "me", "can", "you", "could"}


def phrase(text):
    return " ".join(search.tokens(text))


def semantic(action):
    """Terms bound to the operation, never to the description of another action."""
    route = action["routes"][0]
    op = route.get("operation", route.get("command", ""))
    prop = route.get("property")
    labels = []
    if op in {"make", "album_create", "create_folder"}:
        labels += ["neu", "erstellen", "anlegen", "create"]
    if op == "album_create":
        labels += ["album", "fotoalbum"]
    if op == "album_assets":
        labels += [
            "albumfotos",
            "albumbilder",
            "albuminhalt",
            "album",
            "bilder",
            "photos",
            "contents",
            "list",
        ]
    if op == "sample_rate":
        labels += ["samplerate", "abtastrate", "hz", "khz"]
    if op == "select":
        labels += ["activate", "aktivieren", "auswaehlen", "front", "vorn", "vorne"]
    if op == "move":
        labels += ["folder", "ordner"]
    if op == "set" and prop == "name":
        labels += ["umbenennen", "rename"]
    if op == "rename" or op == "rename_folder":
        labels += ["umbenennen", "rename"]
    if op == "get" and prop in ("content", "text", "body", "plaintext"):
        labels += ["say", "content", "inhalt"]
    if op == "set" and prop == "color":
        labels += ["color", "farbe"]
    if op == "set_favorite":
        labels += ["favoriten", "favorite", "favorites", "add", "photo"]
    if op == "get" and prop == "locked":
        labels += ["locked"]
    if op == "set" and prop == "locked":
        labels += ["sperren", "lock"]
    if op == "get" and prop == "path":
        labels += ["speicherort", "path"]
    if op == "get" and prop == "text":
        labels += ["webseite", "text"]
    if op == "get" and prop == "size":
        labels += ["groesse", "bytes"]
    if op == "set" and prop == "completed":
        labels += ["abhaken", "erledigen", "abschliessen", "complete"]
    if op == "set" and prop in ("start date", "end date"):
        labels += ["verschieben", "verlegen", "reschedule"]
    if op == "get" and prop == "physical size":
        labels += ["belegt", "speicherplatz", "disk", "allocated", "platzbedarf"]
    if op == "get" and prop == "size":
        labels += ["logical", "length", "logische", "laenge"]
    if op == "get" and prop in {"URL", "url"}:
        labels += ["adresse", "seitenadresse", "seite", "page", "url"]
    if op == "get" and prop == "source":
        labels += ["html", "quelltext", "seitenquelltext", "source", "page", "seite"]
    if op == "import":
        labels += ["scan", "scans", "importiere", "import"]
    if op == "attachments":
        labels += ["beilagen", "enclosures", "list"]
    if op == "tracks":
        labels += ["tracks", "spuren", "spurliste"]
    if op == "get" and prop == "modification date":
        labels += ["zuletzt", "geaendert"]
    if op == "get" and prop == "creation date":
        labels += ["erstellt", "created"]
    if op in ("list_folder", "tabs"):
        labels += ["inhalt", "enthalten", "stecken", "enthaltene"]
    if op == "get" and prop == "completed":
        labels += ["complete", "erledigt", "abgehakt"]
    if op in ("duration", "get") or action["id"] == "duration":
        if prop == "duration" or action["id"] == "duration":
            labels += ["dauer", "duration", "playing", "time", "length", "laenge"]
            labels += ["video", "media", "audio", "clip", "seconds"]
    if op == "attachments":
        labels += ["anhang", "anhaenge", "attachments", "notiz"]
    if op == "append":
        labels += ["end", "ende", "add", "absatz", "paragraph", "ergaenze", "erweitere"]
    if op == "tabs":
        labels += ["geoeffnet", "offen", "opened"]
    if op == "get" and prop == "due date":
        labels += ["faellig"]
    if op in ("list", "folders", "list_folder", "tabs", "tracks", "track_list"):
        labels += ["auflisten", "liste", "list"]
    # The same property has different common phrasings in different object classes.
    if prop == "modified":
        labels += ["ungespeichert", "aenderungen", "unsaved"]
    if prop == "allday event":
        labels += ["allday", "ganztags"]
    if prop == "data size":
        labels += ["space", "speicherplatz", "movie", "video"]
    if op == "revert":
        labels += ["undo", "rueckgaengig", "bearbeitungen", "bild"]
    if op == "list" and "folder" in action.get("params", {}):
        labels += ["files", "subfolders", "directory", "dateien", "ordner"]
    if op == "write_text":
        labels += ["write", "ersetzen", "inhalt", "replace", "speichere", "text", "datei"]
    if op == "convert" and route.get("adapter") == "windows.paint":
        labels += ["copy", "kopie", "image", "bitmap"]
    if route.get("kind") == "cli" and action["id"].startswith("to-"):
        labels += ["speichern", "save", "convert", "export"]
    return set(labels)


_PHRASES = [
    (re.compile(r"\b(?:" + pattern + r")\b"), word)
    for pattern, word in (
        ("all day|ganzen tag|den ganzen tag", "allday"),
        ("second power|power of two|hoch zwei|hoch 2|squared", "square"),
        ("square root|quadrat wurzel", "quadratwurzel"),
        ("gegen (?:den )?uhrzeigersinn|anti clockwise|counter clockwise", "counterclockwise"),
        ("wie spaet|um wie viel uhr|what time", "wann"),
        ("findet statt|stattfinden|takes place|taking place|take place", "ort"),
        ("backwards|left to right|von links nach rechts", "horizontal"),
        ("datei name|file name", "filename"),
        ("on my mac|auf meinem mac|on this computer|auf diesem rechner", ""),
        ("where (is|was)", "where"),
        ("what s", "what"),
        ("subject line", "subject"),
        ("outgoing email|mail draft", "outgoing message"),
        ("permission to edit|allowed to edit|darf ich bearbeiten", "writable"),
        ("make a copy|make a duplicate", "duplicate"),
        ("aender den|aendere den", "aendern"),
        ("where can i find", "where"),
        ("how long|wie lange", "dauer"),
        ("mark as|markiere als", "set"),
        ("file extension|datei endung", "extension"),
        ("woerter suchen|search for text", "suchen"),
    )
]


def _calculation(raw):
    """Distinguish a remainder from a total, and a side from its square's area."""
    bag = set(raw)
    if bag & (_ALIASES["divide"] | _ALIASES["multiply"] | _ALIASES["reciprocal"]):
        return None
    if bag & {
        "spent",
        "paid",
        "used",
        "ausgegeben",
        "bezahlt",
        "verbraucht",
        "abgezogen",
    } and bag & {"uebrig", "bleibt", "verbleibt", "rest", "left", "remaining", "remain", "remains"}:
        return "subtract"
    if bag & {"square", "quadrat", "quadrats", "quadratisch", "quadratische", "quadratischen"}:
        area = {"flaeche", "flaecheninhalt", "area"}
        side = {"seite", "seitenlaenge", "kante", "kantenlaenge", "side", "edge"}
        if bag & area and bag & side:
            # A request often follows a sentence describing the known measurement.
            markers = {"find", "calculate", "determine", "what", "berechne", "bestimme", "wie"}
            start = max((i for i, t in enumerate(raw) if t in markers), default=len(raw))
            for term in raw[start:]:
                if term in area | side:
                    return "quadratwurzel" if term in side else "square"
    return None


def contextual(terms, chosen, query, postings):
    """Keep arguments and conversational context out of the posting intersection."""
    bag = set(terms)
    omit = set()
    add = []
    raw = search.tokens(query)
    if chosen:
        omit |= {"habe", "brauche", "benoetige", "app", "augenblicklich", "steht", "enthalten"}
        if bag & _ALIASES["tab"] and bag & {"front", "vorn", "vorne", "vordergrund"}:
            if bag & {"bring", "bringe", "hole", "hol", "holen", "switch", "move", "wechsle"}:
                omit |= {"bring", "bringe", "hole", "hol", "holen", "move", "switch", "wechsle"}
                add.append("activate")
        if not bag & _WRITE_CUES:
            if "steht" in raw and bag & {"seite", "webseite", "webpage"}:
                omit |= {"offenen", "offene", "geoeffneten", "geoeffnete"}
                add.append("text")
            if (
                "album" in bag
                and set(raw) & {"fotos", "photos", "pictures", "bilder"}
                and (set(raw) & _READ or bag & {"inhalte", "contents", "albuminhalt"})
            ):
                add.append("albuminhalt")
            if any(w in _ALIASES["folder"] or w.endswith("ordner") for w in bag) and set(raw) & {
                "liegt",
                "liegen",
                "drin",
                "enthaelt",
                "steckt",
                "befinden",
                "inside",
                "contains",
            }:
                add.extend(["folder", "list"])
        if bag & {"adresse", "url", "seitenadresse"} and bag & {"seite", "webseite", "page"}:
            omit |= {"lautet", "genaue", "angezeigt", "wird", "current", "currently", "displayed"}
        if bag & {"ergaenze", "ergaenz", "erweitere"} and bag & {"notiz", "absatz", "zeile"}:
            omit.add("um")
        if "writable" in bag:
            omit.add("have")
        if bag & _ALIASES["attachment"]:
            add.append("attachments")
        if bag & _ALIASES["modification"]:
            omit |= {"last", "zuletzt"}
        if bag & {"lies", "text", "read"}:
            omit |= {"geoeffneten", "geoeffnete", "offenen"}
        if bag & _CHANGE:
            for quoted in re.findall(r'["„“]([^"“”]+)["“”]', query):
                values = set(search.tokens(quoted))
                if not values & _MUTATE:
                    omit.update(values)
        if bag & _CREATE:
            # Named containers may have a free-form name, never an extra operation.
            names = [w for w in raw if w not in {"die", "den", "das", "the", "meine", "my"}]
            for noun, marker, value in zip(names, names[1:], names[2:], strict=False):
                if (
                    noun in _ALIASES["folder"] | _ALIASES["list"] | {"album", "gruppe", "group"}
                    and marker in {"namens", "genannt", "called", "named", "fuer", "for"}
                    and value not in postings
                    and value not in _ALIASES
                ):
                    omit.update({marker, value})
        if bag & _ALIASES["open"] and bag & _ALIASES["folder"]:
            omit |= {"downloads", "desktop", "dokumente", "documents", "pictures"}
        if {"saved", "where"} <= set(raw) or {"gespeichert", "wo"} <= set(raw):
            add.append("path")
            omit |= {"gespeichert", "saved"}
        if bag & _ALIASES["priority"] and bag & {"mark", "set", "markiere", "setzen"}:
            omit |= {"mark", "markiere", "high", "low", "medium", "hoch", "niedrig"}
            add.append("set")
        if bag & _ALIASES["duration"]:
            omit |= {"run", "runs", "playing", "play", "spielt", "laeuft"}
        if bag & _ALIASES["resize"] or bag & _ALIASES["crop"]:
            omit |= {"pixels", "px", "pixel", "by", "x", "auf"}
            omit.update(t for t in terms if t.isdecimal())
        if bag & {"webseite", "website", "page", "seite", "webpage"} and bag & {
            "text",
            "inhalt",
            "url",
        }:
            omit |= {"offen", "geoeffnet", "open", "opened"}
        if bag & _ALIASES["move"] and bag & (_ALIASES["ende"] | _ALIASES["start"]):
            omit |= set(
                "halb viertel eins zwei drei vier fuenf sechs sieben acht "
                "neun zehn elf zwoelf uhr".split()
            )
            omit.update(t for t in terms if t.isdecimal())
        if bag & _CHANGE and bag & (_ALIASES["nickname"] | _ALIASES["name"] | _ALIASES["subject"]):
            for marker in ("auf", "in", "to"):
                if len(raw) >= 2 and raw[-2] == marker and raw[-1] not in _ALIASES:
                    omit.add(raw[-1])
        if "namen" in bag and bag & {"gib", "gebe", "give"}:
            omit.update({"namen", "gib", "gebe", "give"})
            suffix = terms[terms.index("namen") + 1 :]
            if not set(suffix) & _MUTATE:
                omit.update(suffix)
            add.append("rename")
        if any("windows.explorer" in k for k in chosen):
            if "move" in bag and "from" in raw and "into" in raw and "folder" in bag:
                # The named source and destination are not required to be in the index.
                omit.update(t for t in terms if t not in _ALIASES and t not in _MUTATE)
                add.append("file")
            if "move" in bag:
                omit.add("from")
        if any(k.endswith(".paint") for k in chosen) and bag & _ALIASES["convert"]:
            omit.add("es")
    if bag & _ALIASES["search"] and bag & _ALIASES["tab"]:
        omit |= {"offenen", "offene", "geoeffneten", "open", "opened"}
    if "make" in bag and bag & (_ALIASES["color"] - {"color", "farbe", "colour"}):
        omit.add("make")
        add.append("set")
    if "allday" in bag and bag & {"make", "last", "set", "mark", "setzen", "machen"}:
        omit.update({"make", "last", "mark", "machen"})
        add.append("set")
    if {"findet", "statt"} <= bag:
        omit.update({"findet", "statt"})
        add.append("ort")
    if bag & _ALIASES["undo"]:
        omit.add("machen")
    if bag & {"aenderungen", "ungespeichert", "unsaved"}:
        omit.update({"offenen", "offene", "open", "opened"})
    if bag & {"jpeg", "jpg", "png", "bmp", "tiff", "pdf", "gif"}:
        omit.update({"version", "format"})
        if bag & _ALIASES["save"]:
            omit.update({"printing", "drucken"})
    if chosen and any("windowscalculator" in k for k in chosen):
        if not bag & _MUTATE and (operation := _calculation(raw)):
            return [operation]
        omit.update({"raise", "get", "zahl", "number", "by", "viel", "much"})
        if {"away", "from"} <= set(raw) and "take" in raw:
            omit |= {"away", "left", "from"}
            add.append("subtract")
        if "square" in bag:
            omit.add("power")
    return list(dict.fromkeys([w for w in terms if w not in omit] + add))


def question(text, platform=None):
    raw = search.tokens(text)
    bag = set(raw)
    if bag & _NEGATED:
        # Only a self-contained positive clause before an explicit contrast survives.
        clauses = re.split(
            r"[,;]\s*(?:(?:aber|but)\s+)?(?:nicht|not)\b", text, maxsplit=1, flags=re.I
        )
        if len(clauses) != 2:
            clauses = re.split(
                r"\b(?:so (?:that )?i (?:don.t|do not)|damit ich nicht)\b",
                text,
                maxsplit=1,
                flags=re.I,
            )
        if len(clauses) != 2 or not (
            set(search.tokens(clauses[0])) & (_MUTATE | {"lock", "sperren"})
        ):
            return [], False, False
        return question(clauses[0], platform)
    # Normalize phrases before stop words remove their grammar ("all day", "hoch zwei").
    normalized = " ".join(raw)
    for pattern, word in _PHRASES:
        normalized = pattern.sub(word, normalized)
    # Disk usage alone may refer to a volume. Require file context for this alias.
    if "plattenbelegung" in bag and bag & {"datei", "file"}:
        normalized = re.sub(r"\bplattenbelegung\b", "speicherplatz", normalized)
    tokens = search.query_words(normalized)
    for verbs, sep, word in (
        ({"mach", "mache", "machen"}, "auf", "oeffnen"),
        ({"lege", "leg", "legen"}, "an", "anlegen"),
        ({"benenne", "benenn", "benennen"}, "um", "umbenennen"),
        ({"liste", "listet"}, "auf", "auflisten"),
        ({"fuege", "fueg"}, "hinzu", "hinzufuegen"),
    ):
        if verbs & bag and sep in bag:
            tokens = [t for t in tokens if t not in verbs and t != sep] + [word]
    if {"viele", "wie"} <= bag or {"how", "many"} <= bag:
        tokens = [t for t in tokens if t not in {"many", "viele", "viel"}]
    if "vierteldrehung" in bag:
        tokens = [t for t in tokens if t != "vierteldrehung"] + ["90", "grad"]
    if ({"left", "right"} <= bag or {"links", "rechts"} <= bag) and bag & _ALIASES["mirror"]:
        tokens = [t for t in tokens if t not in ("left", "right", "links", "rechts")] + [
            "horizontal"
        ]
    if "apple" in tokens and len(tokens) > 1:
        tokens.remove("apple")
    if (
        "windows" in tokens
        and len(tokens) > 1
        and (platform or runtime.host_platform()) == "windows"
    ):
        tokens.remove("windows")
    terms = list(dict.fromkeys(t for t in tokens if t not in _FILLERS | _READ))
    if len(terms) == 1 and len(bag) > 1 and bag & _FRAME and not bag & _READ:
        return [], False, False
    if not terms and bag & _READ:
        terms = ["lesen"]
    reading = bool(
        bag & _READ
        or {"was", "steht"} <= bag
        or bag
        & {
            "wann",
            "wie",
            "wo",
            "when",
            "how",
            "where",
            "sind",
            "ist",
            "brauche",
            "benoetige",
            "does",
            "is",
        }
    )
    # A description may precede an explicit instruction in a separate sentence.
    if len(re.split(r"[.!?]\s+", text.strip())) > 1 and set(terms) & _WRITE_CUES:
        reading = False
    if platform != "windows" and bag & {"highlight", "reveal"}:
        reading = False
    return terms, reading, bool(bag & _FRAME)


_WRITE_CUES = (
    _MUTATE
    | _ALIASES["save"]
    | _ALIASES["replace"]
    | _ALIASES["rotate"]
    | _ALIASES["mirror"]
    | _ALIASES["resize"]
    | _ALIASES["copy"]
    | _ALIASES["open"]
    | _ALIASES["close"]
    | _ALIASES["crop"]
    | _ALIASES["activate"]
    | {
        "write",
        "schreibe",
        "mark",
        "revert",
        "export",
        "import",
        "ergaenze",
        "ergaenz",
        "erweitere",
    }
)
_WRITE_CUES -= {
    "geschlossen",
    "groesse",
    "bildgroesse",
    "offen",
    "offene",
    "offenen",
    "opened",
    "geoeffneten",
    "geoeffnete",
}


def _followup(text):
    """A read question or description followed by a distinct direct instruction."""
    clauses = re.split(r"[.!?]\s+", text.strip())
    if len(clauses) != 2:
        return None
    before, request = map(search.tokens, clauses)
    if set(before + request) & (_WRITE_CUES | {"and", "und", "then", "dann", "if", "wenn"}):
        return None
    if set(request) & (_READ | {"wie", "wo", "how", "where", "ob", "whether"}):
        return None
    if request and request[0] in {"bitte", "please"}:
        request = request[1:]
    addressed = tuple(request[:2]) in {
        ("kannst", "du"),
        ("koenntest", "du"),
        ("can", "you"),
        ("could", "you"),
    }
    if addressed:
        request = request[2:]
    if not request:
        return None
    for verbs, action in (
        (task_language.REVEAL, ("windows.explorer", "reveal")),
        (_ALIASES["convert"], ("windows.paint", "convert")),
    ):
        if request[0] in verbs or (addressed and request[-1] in verbs):
            return action
    return None


_GENERIC = {
    "file",
    "datei",
    "dokument",
    "document",
    "object",
    "objekt",
    "text",
    "bild",
    "image",
    "picture",
    "foto",
    "video",
    "mail",
    "app",
    "folder",
    "ordner",
    "get",
    "set",
    "read",
    "write",
    "lesen",
    "aendern",
    "open",
    "oeffnen",
}


def evidence(terms, scores, candidates, rows):
    """Rank incomplete matches only inside a single, already identified product.

    A parameter name, app name or incidental description never suffices. Require
    evidence from the operation, title, intent, or property and discount vocabulary
    that is shared across the entire product. Never infer a destructive action.
    """
    required = set(terms) & (_DELETE | _RENAME)
    if required:
        # A rename may include the new name. Never infer a deletion from context.
        if required & _DELETE:
            return {}
    strong = {"operation", "title", "thing", "intents", "capability", "id", "contract"}
    known = [(term, table) for term, table in zip(terms, scores, strict=True) if table]
    matches = {}
    covered = set().union(*(table.keys() for _, table in known))
    for i in candidates & covered:
        action = rows[i][1]["action"]
        effect = action.get("effect", "read")
        if effect == "destructive":
            continue
        hits = [
            (term, table[i], len(table))
            for term, table in known
            if i in table and table[i][1] in strong
        ]
        words = {term for term, _, _ in hits}
        if not hits or not required <= words:
            continue
        if effect != "read" and not words & _WRITE_CUES:
            if action["routes"][0].get("adapter") != "windows.calculator":
                continue
        if effect == "read" and set(terms) & _WRITE_CUES:
            continue
        # A distinctive property may be the only known word in a longer question.
        rare = any(w not in _GENERIC and n <= max(2, len(candidates) // 4) for w, _, n in hits)
        if set(terms) & _ALIASES["search"] and not words & _ALIASES["search"] and effect != "read":
            continue
        if not rare and (len(hits) < 2 or not words - _GENERIC):
            continue
        if len(hits) * 2 < len(known) or len(hits) * 6 < len(terms):
            continue
        total = sum(v * (1 + math.log((len(candidates) + 1) / (n + 1))) for _, (v, _), n in hits)
        matches[i] = (total, sorted({field for _, (_, field), _ in hits}))
    if not matches:
        return {}
    threshold = max(score for score, _ in matches.values()) * 0.65
    return {i: rank for i, rank in matches.items() if rank[0] >= threshold}


class Index:
    """Immutable postings for all the active packages of a single catalog revision."""

    def __init__(self, cards, *, enrichment=None):
        self.rows = []
        self.postings = defaultdict(dict)
        self.filters = defaultdict(set)
        self.names = defaultdict(set)
        self.platform = None
        self.operations = defaultdict(set)
        self.ids = defaultdict(set)
        self.titles = defaultdict(set)
        self.title_phrases = []
        self.apps = []
        self.by_card = defaultdict(list)
        self.by_surface = defaultdict(set)
        self.by_effect = defaultdict(set)
        for item, docs in cards:
            card = item["card"]
            cid, app = card["id"], card["app"]
            self.platform = card.get("platform")
            short = app["name"].split(" (")[0]
            names = (short, app["name"], *_APPS.get(app["id"].lower(), ()))
            self.apps.append({"card_id": cid, "app": app["name"], "actions": len(docs)})
            for name in (cid, app["id"], *names):
                self.filters[search.fold(name)].add(cid)
            for name in names:
                words = tuple(search.tokens(name))
                if words and (len(words) > 1 or len(words[0]) > 2):
                    self.names[words].add(cid)
                if app["id"].lower().startswith("com.apple."):
                    self.filters["apple " + search.fold(name)].add(cid)
            for doc in docs:
                i = len(self.rows)
                action = doc["action"]
                self.operations[task_language.concept(action["routes"][0])].add(i)
                masks = surfaces.for_action(card, action, doc["entry"])
                self.rows.append((item, doc, masks))
                self.by_card[cid].append(i)
                self.by_effect[action.get("effect", "read")].add(i)
                for key in (action["id"], cid + "/" + action["id"]):
                    self.ids[search.fold(key)].add(i)
                self.title_phrases.append(
                    frozenset(phrase(t) for t in doc.get("title", {}).values())
                )
                for title in doc.get("title", {}).values():
                    self.titles[search.fold(cid), search.fold(title.strip())].add(i)
                for field, bag in doc["words"].items():
                    self.add(i, field, search.WEIGHTS[field], bag)
                self.add(i, "operation", 10, semantic(action))
                if enrichment is not None:
                    # The caller binds the phrases to this action. They may contribute
                    # otherwise missing vocabulary, never IDs, routes or effect changes.
                    phrases = enrichment(item, doc)
                    if isinstance(phrases, list):
                        for label in phrases:
                            if isinstance(label, str):
                                self.add(i, "contract", 3, search.tokens(label))
                for mask in masks:
                    for alias in (mask.get("id"), mask["state"], *mask.get("anchors", [])):
                        if alias:
                            self.by_surface[alias].add(i)
                    self.add(
                        i,
                        "surface",
                        4,
                        search.tokens(" ".join([mask["state"], *mask.get("anchors", [])])),
                    )
        self.count = len(self.rows)
        self.rarity = {
            word: 1 + math.log1p(self.count / len(hits)) * 0.15
            for word, hits in self.postings.items()
        }

    def add(self, i, field, weight, terms):
        for token in terms:
            bucket = self.postings[token]
            if i not in bucket or bucket[i][0] < weight:
                bucket[i] = weight, field

    def select(self, app):
        if not app:
            return None
        name = search.fold(app.strip())
        if name in self.filters:
            return self.filters[name]
        pathway = runtime.atlas_pathway()
        for key, local in getattr(getattr(pathway, "search", None), "GERMAN_APPS", {}).items():
            if name in (search.fold(local), "apple " + search.fold(local)):
                return self.filters.get(search.fold(key), set())
        return set()

    def scoped(self, terms, chosen):
        """Longest exact product names. Don't mistake 'file' in 'file size' for a tool."""
        for n in range(min(len(terms), 5), 0, -1):
            for start in range(len(terms) - n + 1):
                name = tuple(terms[start : start + n])
                ids = self.names.get(name)
                if not ids or (
                    n == 1
                    and name[0]
                    in {
                        "file",
                        "datei",
                        "zip",
                        "unzip",
                        "size",
                        "text",
                        "open",
                        "image",
                        "mailbox",
                        "cut",
                        "split",
                        "touch",
                        "head",
                        "tail",
                        "sort",
                        "find",
                        "test",
                        "copy",
                    }
                ):
                    continue
                if chosen is not None and not ids & chosen:
                    continue
                return terms[:start] + terms[start + n :], ids if chosen is None else ids & chosen
        return terms, chosen

    def matches(self, query, app, effect, surface):
        chosen = self.select(app)
        terms, reading, framed = question(query, self.platform)
        inferred = False
        followup = None
        ids = self.ids.get(search.fold(query.strip()))
        # A caller can paste a displayed title back into its exact card. Preserve
        # qualifications such as "without mounting" which are part of that title.
        named = False
        if not ids and app and query.strip():
            ids = self.titles.get((search.fold(app.strip()), search.fold(query.strip())))
            named = bool(ids)
        if not ids and query.strip() and not terms:
            return [], False
        if not ids:
            terms, chosen = self.scoped(terms, chosen)
            raw = search.tokens(query)
            if (
                chosen
                and set(raw) & {"etikett", "label", "etikettennummer"}
                and (
                    set(raw) & {"should", "soll", "sollte"}
                    and set(raw) & {"farbe", "color", "colour"}
                )
            ):
                return [], False
            bag = set(raw)
            if chosen and not bag & _NEGATED:
                concept = task_language.intent(raw, query)
                if self.platform == "windows":
                    same_file = task_language.location_and_highlight(raw)
                    if same_file:
                        concept = ("windows.explorer", "reveal")
                    calculator = any("windowscalculator" in k for k in chosen)
                    if bag & {"oder", "or"} and (
                        concept or calculator or bag & _ALIASES["convert"]
                    ):
                        return [], False
                    if (
                        not same_file
                        and concept == ("windows.explorer", "reveal")
                        and (
                            bag & (_WRITE_CUES | {"and", "und", "dann", "then"})
                            or (bag & _ALIASES["folder"] and not bag & _ALIASES["file"])
                        )
                    ):
                        return [], False
                    if calculator:
                        concept = task_language.calculator_phrase(raw, terms, query, concept)
                        if concept == ():
                            return [], False
                    if reading:
                        followup = concept if same_file else _followup(query)
                if concept:
                    bound = {
                        n
                        for n in self.operations.get(concept, ())
                        if self.rows[n][0]["card"]["id"] in chosen
                    }
                    if bound:
                        ids, terms, inferred = bound, [], True
            scoped_terms = [] if inferred else contextual(terms, chosen, query, self.postings)
            if terms and not scoped_terms:
                return [], False
            terms = scoped_terms
        else:
            terms, reading, framed = [], False, False
        if chosen is not None and not chosen:
            return [], False
        sought = set(terms)
        candidates = ids
        scores = []
        # Arguments are not action keywords. A numeric operand is optional only within
        # a known calculator. A named object is never interpreted as an instruction.
        omitted = False
        if terms and chosen and any("windowscalculator" in k for k in chosen):
            terms = [t for t in terms if not t.isdecimal()]
            if not terms:
                return [], False
        if chosen and "com.apple.notes" in " ".join(chosen) and sought & {"ordner", "folder"}:
            nouns = [n for n in ("ordner", "folder") if n in terms]
            if (
                reading or "welche" in search.tokens(query) or sought & {"stecken", "list"}
            ) and not sought & _MUTATE:
                start = terms.index(nouns[0]) + 1
                if start == len(terms) - 1 and terms[start] not in self.postings:
                    terms = terms[:start]
                    omitted = True
                reading = True
        if chosen and any(k.endswith(".live") for k in chosen) and sought & {"open", "offen"}:
            terms = [t for t in terms if t not in {"open", "offen"}]
            chosen = {k for k in chosen if k.endswith(".live")}
        if (
            chosen
            and any(k.endswith(".project") for k in chosen)
            and set(search.tokens(query)) & {"gespeicherte", "gespeicherten", "stored", "saved"}
        ):
            chosen = {k for k in chosen if k.endswith(".project")}
        scope = None
        if chosen:
            scope = set().union(*(self.by_card.get(k, ()) for k in chosen))
        # Narrow before postings and fallback scoring. An empty filter must not
        # turn into an unrestricted search, even on a large device catalogue.
        eligible = scope
        for value, table in ((surface, self.by_surface), (effect, self.by_effect)):
            if value:
                bucket = table.get(value)
                if not bucket:
                    return [], False
                eligible = bucket if eligible is None else eligible & bucket
                if not eligible:
                    return [], False
        allow_partial = bool(
            scope
            and len(terms) > 1
            and len({self.rows[i][0]["card"]["app"]["id"] for i in scope}) == 1
        )
        lookup_phrase = phrase(query)
        for term in terms:
            hits = {}
            # Once an exact intersection is required, remaining postings can
            # only remove candidates. Partial ranking still needs every score.
            domain = eligible if allow_partial or candidates is None else candidates
            alternatives = _ALIASES.get(term, set()) | search.expansions(term) | {term}
            for word in alternatives:
                bucket = self.postings.get(word)
                if not bucket:
                    continue
                rarity = self.rarity[word]
                factor = rarity * (1 if word == term else 0.68)
                matches = (
                    bucket.items()
                    if domain is None
                    else ((i, bucket[i]) for i in bucket.keys() & domain)
                )
                for i, (weight, field) in matches:
                    value = weight * factor
                    if i not in hits or value > hits[i][0]:
                        hits[i] = (value, field)
            if not hits and not allow_partial:
                return [], False
            candidates = hits.keys() if candidates is None else candidates & hits.keys()
            if not candidates and not allow_partial:
                return [], False
            scores.append(hits)
        suggestions = {}
        if allow_partial and not candidates:
            suggestions = evidence(terms, scores, eligible, self.rows)
            candidates = suggestions.keys()
            omitted = True
        if candidates is None:
            candidates = range(self.count) if eligible is None else eligible
        out = []
        for i in candidates:
            item, doc, masks = self.rows[i]
            card, action = item["card"], doc["action"]
            if chosen is not None and card["id"] not in chosen:
                continue
            if surface and not any(
                surface in (m.get("id"), m["state"], *m.get("anchors", [])) for m in masks
            ):
                continue
            kind = action.get("effect", "read")
            if effect and effect != kind:
                continue
            route = action["routes"][0]
            op = route.get("operation", route.get("command"))
            # Only exact IDs or exact displayed titles bypass language guards.
            if (not ids or inferred) and query.strip():
                # Some readers emit a new report file. Keep the write effect visible.
                report = (
                    route.get("kind") == "cli"
                    and route.get("stdout")
                    and action.get("on_existing") == "fail"
                    and action["id"] in {"duration", "info", "metadata"}
                )
                if (
                    reading
                    and kind != "read"
                    and not report
                    and route.get("adapter") != "windows.calculator"
                    and task_language.concept(route) != followup
                ):
                    continue
                if sought & _MUTATE and kind == "read":
                    continue
                if sought & _RENAME and not (
                    op in ("rename", "rename_folder", "rename_track")
                    or (op == "set" and route.get("property") == "name")
                    or "rename" in doc["words"]["id"]
                ):
                    continue
                if sought & {"lock", "sperren", "sperre"} and kind == "read":
                    continue
                if sought & _DELETE and kind != "destructive":
                    continue
                if op in {"rotate_left", "rotate_right"}:
                    # In "lying on its left side; turn it clockwise", the direction
                    # of the requested turn is the last one, not the initial position.
                    directions = _ALIASES["clockwise"] | _ALIASES["counterclockwise"]
                    turn = next((w for w in reversed(terms) if w in directions), None)
                    if turn and (turn in _ALIASES["clockwise"]) != (op == "rotate_right"):
                        continue
                    if sought & _ALIASES["grad"] and any(
                        w.isdecimal() and w != "90" for w in sought
                    ):
                        continue
                if op == "square_root" and "square" in sought and not sought & _ALIASES["root"]:
                    continue
                if card["app"]["id"] == "com.apple.iCal" and op in {"make", "delete", "exists"}:
                    target = "event" if sought & _ALIASES["event"] else "calendar"
                    if route.get("class") != target:
                        continue
            if suggestions:
                total, why = suggestions[i]
                why.append("partial")
            else:
                total = sum(table[i][0] for table in scores)
                why = sorted({table[i][1] for table in scores})
            if ids:
                if inferred:
                    total, why = 80.0, ["operation", "app", "partial"]
                else:
                    total, why = 100.0, ["title", "app"] if named else ["id"]
            elif query.strip():
                if chosen:
                    why.append("app")
                if route.get("class") == "folder playlist" and not sought & _ALIASES["folder"]:
                    total -= 8
                if op == "list_folder" and omitted:
                    total += 12
                if route.get("adapter") in runtime.SCRIPTED:
                    total += 8
                if op == "get" and str(route.get("property", "")).lower() in sought:
                    # A specific property outweighs a generic adapter that returns it
                    # among several other fields.
                    total += 3
                if sought & _CHANGE and op == "rename" and not sought & {"titel", "name", "title"}:
                    total -= 10
                if op == "get" and route.get("class") == "document" and not sought & _MUTATE:
                    prop = str(route.get("property", "")).lower()
                    if (prop == "url" and sought & _ALIASES["url"]) or (
                        prop == "source"
                        and sought & {"html", "source", "quelltext", "seitenquelltext"}
                    ):
                        total += 15
                if lookup_phrase in self.title_phrases[i]:
                    total += 30
            # For conversational discovery, prefer a route with matching tested
            # metadata to otherwise indistinguishable, undocumented candidates.
            if terms or inferred:
                if doc.get("entry") and item.get("receipts"):
                    total += 4
            out.append((round(total, 3), i, why))
        out.sort(
            key=lambda hit: (
                -hit[0],
                self.rows[hit[1]][1]["action"].get("effect", "read") != "read",
                len(self.rows[hit[1]][1]["words"]["title"]),
                self.rows[hit[1]][0]["card"]["id"],
                self.rows[hit[1]][1]["action"]["id"],
            )
        )
        return out, bool(out and (inferred or omitted or (reading and framed)))
