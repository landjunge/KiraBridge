"""German and English wording for card actions: readable labels and query synonyms.

Presentation only. What an action does comes from its card; App Atlas companion texts
(`kb-cardsearch/1`) replace these labels where they exist.
"""

# command -> (German verb, English verb)
VERBS = {
    "get": ("lesen", "read"),
    "exists": ("prüfen, ob vorhanden", "check existence"),
    "set": ("ändern", "change"),
    "make": ("anlegen", "create"),
    "delete": ("löschen", "delete"),
    "move": ("verschieben", "move"),
    "duplicate": ("duplizieren", "duplicate"),
    "add": ("hinzufügen", "add"),
    "remove": ("entfernen", "remove"),
    "import": ("importieren", "import"),
    "export": ("exportieren", "export"),
}

# class -> (German, English)
THINGS = {
    "file": ("Datei", "file"),
    "folder": ("Ordner", "folder"),
    "disk item": ("Objekt auf dem Datenträger", "disk item"),
    "file package": ("Paketdatei", "file package"),
    "alias": ("Alias", "alias"),
    "person": ("Kontakt", "contact"),
    "group": ("Kontaktgruppe", "contact group"),
    "address": ("Anschrift", "address"),
    "email": ("E-Mail-Adresse", "email address"),
    "phone": ("Telefonnummer", "phone number"),
    "url": ("Web-Adresse", "web address"),
    "social profile": ("Social-Profil", "social profile"),
    "related name": ("Bezugsperson", "related name"),
    "custom date": ("eigenes Datum", "custom date"),
    "calendar": ("Kalender", "calendar"),
    "event": ("Termin", "event"),
    "reminder": ("Erinnerung", "reminder"),
    "list": ("Liste", "list"),
    "note": ("Notiz", "note"),
    "document": ("Dokument", "document"),
    "image": ("Bild", "image"),
    "album": ("Album", "album"),
    "media item": ("Medienobjekt", "media item"),
    "user playlist": ("Wiedergabeliste", "playlist"),
    "folder playlist": ("Wiedergabelisten-Ordner", "playlist folder"),
    "EQ preset": ("Equalizer-Voreinstellung", "equalizer preset"),
    "property list file": ("Property-List-Datei", "property list file"),
    "property list item": ("Property-List-Eintrag", "property list item"),
    "XML file": ("XML-Datei", "XML file"),
    "XML element": ("XML-Element", "XML element"),
    "XML attribute": ("XML-Attribut", "XML attribute"),
    "pane": ("Einstellungsbereich", "settings pane"),
}

# Frequent properties; anything else keeps the app's own English term.
PROPERTIES = {
    "name": ("Name", "name"),
    "size": ("Größe", "size"),
    "physical size": ("belegte Größe", "physical size"),
    "body": ("Inhalt", "body"),
    "plaintext": ("Text", "plain text"),
    "text": ("Text", "text"),
    "id": ("Kennung", "identifier"),
    "path": ("Pfad", "path"),
    "comment": ("Kommentar", "comment"),
    "creation date": ("Erstellungsdatum", "creation date"),
    "modification date": ("Änderungsdatum", "modification date"),
    "due date": ("Fälligkeit", "due date"),
    "start date": ("Beginn", "start date"),
    "end date": ("Ende", "end date"),
    "completed": ("Erledigt-Status", "completed"),
    "flagged": ("Markierung", "flag"),
    "priority": ("Priorität", "priority"),
    "description": ("Beschreibung", "description"),
    "location": ("Ort", "location"),
    "summary": ("Betreff", "summary"),
    "first name": ("Vorname", "first name"),
    "last name": ("Nachname", "last name"),
    "middle name": ("zweiter Vorname", "middle name"),
    "organization": ("Firma", "organisation"),
    "birth date": ("Geburtsdatum", "birth date"),
    "value": ("Wert", "value"),
    "locked": ("Sperre", "locked"),
    "label index": ("Farbmarkierung", "label colour"),
    "duration": ("Dauer", "duration"),
    "label": ("Bezeichnung", "label"),
}

# parameter name -> (German, English)
PARAMETERS = {
    "object": ("Objekt", "object"),
    "container": ("Zielbehälter", "container"),
    "source": ("Quelle", "source"),
    "target": ("Ziel", "target"),
    "value": ("Neuer Wert", "new value"),
    "item": ("Eintrag", "item"),
    "calendar": ("Kalender", "calendar"),
    "folder": ("Ordner", "folder"),
    "name": ("Name", "name"),
    "body": ("Inhalt", "body"),
    "due": ("Fällig am", "due"),
    "start": ("Beginn", "start"),
    "end": ("Ende", "end"),
    "summary": ("Betreff", "summary"),
    "key": ("Schlüssel", "key"),
    "label": ("Bezeichnung", "label"),
    "prefix": ("Namensanfang", "prefix"),
    "suffix": ("Endung", "suffix"),
    "width": ("Breite", "width"),
    "height": ("Höhe", "height"),
}

# Words that mean the same when searching. Written folded (see search.fold).
SYNONYMS = (
    ("lesen", "anzeigen", "zeigen", "abfragen", "get", "read", "show"),
    ("aendern", "setzen", "set", "change", "bearbeiten", "edit"),
    ("umbenennen", "rename", "name"),
    (
        "anlegen",
        "erstellen",
        "neu",
        "neue",
        "neuen",
        "neues",
        "make",
        "create",
        "new",
        "hinzufuegen",
        "add",
    ),
    ("loeschen", "entfernen", "delete", "remove"),
    ("verschieben", "move"),
    ("kopieren", "duplizieren", "copy", "duplicate", "cp"),
    ("umwandeln", "konvertieren", "wandeln", "convert"),
    ("pruefsumme", "checksum", "hash"),
    ("groesse", "size"),
    ("speicherplatz", "belegte"),
    ("datei", "file"),
    ("ordner", "folder", "verzeichnis", "directory"),
    ("bild", "image", "foto", "photo", "picture"),
    ("termin", "event", "kalender", "calendar"),
    ("erinnerung", "reminder", "aufgabe", "todo"),
    ("notiz", "note"),
    ("kontakt", "person", "contact", "adresse", "address"),
    ("wiedergabeliste", "playlist"),
    ("ton", "audio", "sound"),
    ("komprimieren", "packen", "zip", "compress", "archive"),
)

# Words a sentence needs but a card never is about. Folded.
FILLERS = frozenset(
    "am an auf bei das dem den der des die ein eine einem einen einer im in ist mit "
    "vom von wie zu zum zur a at for from is of on the to with".split()
)
