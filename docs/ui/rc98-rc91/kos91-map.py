"""KirOS RC91 native inventory. Run in KiraBridge with Python 3, redirect stdout to TSV.
Manual semantic IDs, one row per template/option. The result column is intentionally
open: observed results belong in the acceptance report keyed by ID and build.
When porting, reconcile the source hash, references, conditions and menu order."""

import csv
import hashlib
import io
import re
import subprocess
import sys
import tarfile

REV = "735825b7e8027c03b23717196c7a042fd7a5cc50"
HASH = "cc8c013a53d0b29e05548d1a719a9855d1234793485e67a2c7f3def7f466ac42"
DIR = "integrations/desktop/"
builder = "scripts/build_desktop_app.py"
archive = subprocess.check_output(["git", "archive", REV, DIR, builder])
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
    files = {f.name: tar.extractfile(f).read() for f in tar if f.isfile()}
manifest = files[builder].decode().split("native_sources = [")[1].split("]")[0]
names = ["main.swift"] + re.findall(r'desktop/(.*?\.swift)"', manifest)
names += ["pty/FamilyOwnedPTY.c", "pty/FamilyOwnedPTY.h", "pty/FamilyPTYChild.c"]
digest = hashlib.sha256()
for name in names:
    digest.update(name.split("/")[-1].encode() + b"\0" + files[DIR + name])
if digest.hexdigest() != HASH:
    raise ValueError("Companion source mismatch")

rows = []
ids = set()


def add(key, pos, label, action, source, condition="Standard"):
    file, num = source.split(":")
    path = (
        DIR
        + {
            "m": "main",
            "s": "FamilyShell",
            "b": "FamilySidebar",
            "w": "KirOSWorkspace",
            "r": "KirOSResultsView",
            "x": "FamilyShowbox",
        }[file]
        + ".swift"
    )
    line = files[path].decode().splitlines()[int(num) - 1].strip()
    if not line or key in ids:
        raise ValueError(key)
    ids.add(key)
    rows.append(
        [
            "kiros." + key,
            pos,
            label,
            action,
            condition,
            "offen",
            "0.8.0rc91",
            REV,
            path + ":" + num,
            line,
        ]
    )


add("menu.about", "Menü KirOS · 1", "Über KirOS", "showAbout", "m:304")
add("menu.quit", "Menü KirOS · 2", "KirOS beenden", "NSApplication.terminate", "m:309")
for n, (key, name) in enumerate(
    [("close", "Schließen"), ("mini", "Minimieren"), ("zoom", "Zoom/Vollbild")], 1
):
    add("window." + key, f"Fensterleiste links · {n}", name, "AppKit · " + name, "m:435")
for key, pos, name, action, line in [
    ("sidebar", "links nach Ampel", "Teamleiste einblenden / ausblenden", "toggleSidebar", 662),
    ("magnet", "zentriert", "Magnetmodus an / aus", "toggleMagnet", 665),
    ("settings", "rechts vor Inspektor", "Einstellungen", "openConsoleSettings", 688),
    (
        "inspector",
        "rechts außen",
        "Ergebnisvorschau einblenden / ausblenden",
        "toggleInspector",
        695,
    ),
]:
    add("toolbar." + key, "Fensterleiste · " + pos, name, action, f"m:{line}")
add("brand", "Header links", "KirOS", "Produktkennung · OS in kirosBrand", "s:244", "Anzeige")
for i, title in enumerate(
    ["KiraBridge", "ThreadDesk", "4AllPass", "TollGate", "Agent Authority", "KirOS"], 1
):
    for kind, row, line in [("icon", "Icon", 72), ("name", "Name", 92)]:
        key = title.lower().replace(" ", "-")
        add(
            f"header.{kind}.{key}",
            f"Header Mitte · {row} {i}",
            title,
            "openProduct → "
            + ("selectModule(1)" if key == "kiros" else "openStandaloneFamilyProduct"),
            f"s:{line}",
            "Aktiv" if key == "kiros" else "Installation bestimmt Darstellung",
        )
for key, pos, name, action, line in [
    ("locale", "1", "Sprache", "selectLanguage", 453),
    ("locale.de", "1.1", "Deutsch", "Deutsch verwenden", 467),
    ("locale.en", "1.2", "English", "Englisch verwenden", 467),
    ("theme", "2", "Farbschema", "selectTheme", 454),
    ("theme.light", "2.1", "Hell", "Helle Darstellung", 470),
    ("theme.dark", "2.2", "Dunkel", "Dunkle Darstellung", 470),
    ("folder", "3", "KiraBridge-Datenordner öffnen", "openDataFolder", 421),
    ("left", "4", "Showbox-Registerkarten: Showbox links", "Tabzeile links umschalten", 435),
    ("right", "5", "Showbox-Registerkarten: Showbox rechts", "Tabzeile rechts umschalten", 435),
    ("reset", "6", "Seitenleisten zurücksetzen", "resetSidebarLayout", 424),
]:
    add("settings." + key, "Zahnrad · Popover " + pos, name, action, f"s:{line}")
for key, side, title in [("left", "links", "Agenten"), ("right", "rechts", "Details")]:
    pos = f"Seitenleiste {side} · y=4"
    add(key + ".regular", pos + " · 1", title, "Regulären Inhalt zeigen", "x:128", "Tabzeile aktiv")
    add(
        key + ".showbox",
        pos + " · 2",
        "Showbox " + side,
        "Webansicht zeigen",
        "x:129",
        "Tabzeile aktiv",
    )
for key, pos, title, action, line, state in [
    ("choose", "x14 y13", "Team", "teamChosen", 249, "Teammodus"),
    ("solo", "Team · 1", "Einzelmodus", "Einzelmodus wählen", 286, "Teammodus"),
    ("team", "Team · ab 2", "{Team}", "Team auswählen", 290, "je gespeichertem Team"),
    ("create", "Team · Ende", "Neues Team", "createTeam → Teamdialog", 297, "Teammodus"),
    ("worker", "x14 y13", "Worker hinzufügen", "addSoloWorker → Einzelauswahl", 304, "Einzelmodus"),
    (
        "edit",
        "x14 y47",
        "Team bearbeiten / Teammitglieder bearbeiten",
        "editSelectedTeam",
        309,
        "Teammodus",
    ),
    (
        "links",
        "unten",
        "Verknüpfungen",
        "Gespeicherte Verknüpfungen anzeigen",
        317,
        "sofern vorhanden",
    ),
    (
        "profile",
        "Mitgliedskarte · Kopf",
        "{Name, CLI, Modell}",
        "Profil anzeigen",
        329,
        "je Mitglied",
    ),
    (
        "process",
        "Mitgliedskarte · Status",
        "Prozess",
        "Lokalen Prozessstatus anzeigen",
        178,
        "je Mitglied",
    ),
    ("role.worker", "Mitgliedskarte · 1", "W", "Teamdialog für Mitglied", 144, "Teammodus"),
    ("role.coordinator", "Mitgliedskarte · 2", "K", "Teamdialog für Mitglied", 146, "Teammodus"),
    (
        "role.caretaker",
        "Mitgliedskarte · 3",
        "H",
        "Globale Rolle Hausmeister",
        149,
        "Teammodus · deaktiviert",
    ),
]:
    add("left." + key, "Agenten · " + pos, title, action, f"b:{line}", state)
for key, pos, name, action, line, state in [
    ("open", "Schalter", "Team wählen", "showTeamMenu", 1148, ""),
    ("solo", "1", "Einzelmodus", "chooseTeam → Solo", 1159, ""),
    ("select", "ab 2", "{Team}", "chooseTeam", 1164, "je Team"),
    ("new", "nach Trennlinie", "Neues Team", "createTeam → Teamdialog", 1176, ""),
    ("worker", "Ende", "Worker hinzufügen", "addSoloWorker", 1178, "Solo"),
    ("edit", "Ende", "Team bearbeiten", "editSelectedTeam", 1180, "Team"),
]:
    add(
        "picker." + key,
        "Mitte · Startleiste oder Profilnavigation · Team · " + pos,
        name,
        action,
        f"w:{line}",
        "Solo oder linke Leiste zu" + (" · " + state if state else ""),
    )
for key, pos, name, action, line, state in [
    ("name", "oben", "Teamname", "Pflichtfeld", 2088, "Team"),
    ("add", "neben Teammitglieder", "Worker hinzufügen", "Codex-Zeile anfügen", 2114, "Team"),
    ("member", "Zeile · 1", "Name (optional)", "Anzeigenamen setzen", 2304, "je Mitglied"),
    (
        "cli",
        "Zeile · 2",
        "CLI",
        "changeCLI → Modellwahl zurücksetzen",
        2311,
        "keine aktive Sitzung",
    ),
    (
        "model",
        "Zeile · 3 oben",
        "Modell auswählen",
        "Modell für CLI bestimmen",
        2315,
        "Laufende Fremd-CLI deaktiviert",
    ),
    (
        "model.item",
        "Modellmenü",
        "{Modell, Kosten}",
        "Modell auswählen",
        2427,
        "TollGate · je wählbarem Modell",
    ),
    (
        "balance",
        "Zeile · 3 Mitte",
        "Guthaben",
        "Kontostand und Stand per Tooltip",
        2394,
        "bei Verfügbarkeit",
    ),
    (
        "wake",
        "Zeile · 3 unten",
        "Kira bei Abschluss wecken",
        "Rückmeldung für Profil umschalten",
        2281,
        "je Mitglied",
    ),
    ("role", "Zeile · 4", "Teamrolle", "Rolle wählen", 2334, "Team"),
    ("role.worker", "Teamrolle · 1", "Worker", "Worker zuweisen", 2330, "Team"),
    (
        "role.coordinator",
        "Teamrolle · 2",
        "Koordinator",
        "Andere Mitglieder auf Worker setzen",
        2330,
        "Team",
    ),
    (
        "remove",
        "Zeile · 5",
        "Mitglied entfernen",
        "Aus Entwurf entfernen",
        2335,
        "Team · ohne laufende Sitzung",
    ),
    ("links", "unter Liste", "Optionale Verknüpfungen anzeigen", "toggleLinks", 2100, "Team"),
    (
        "thread",
        "Verknüpfungen · 1",
        "ThreadDesk-Verknüpfung",
        "Thread-ID eingeben",
        2090,
        "aufgeklappt",
    ),
    (
        "bridge",
        "Verknüpfungen · 2",
        "KiraBridge-Verknüpfung",
        "Team-ID eingeben",
        2091,
        "aufgeklappt",
    ),
    ("error", "über Fußzeile", "Rückmeldung", "Validierungsfehler anzeigen", 2131, "Fehler"),
    ("cancel", "unten vor Bestätigung", "Abbrechen", "cancelSheet", 2121, "immer"),
    ("save", "unten rechts", "Speichern", "saveSheet → prüfen und speichern", 2124, "Team"),
    ("confirm", "unten rechts", "Auswahl bestätigen", "saveSheet → Worker speichern", 2123, "Solo"),
]:
    add("editor." + key, "Teamdialog · " + pos, name, action, f"w:{line}", state)
for i, (name, line) in enumerate(
    [("Codex", 7), ("Claude", 8), ("Qwen", 9), ("Grok Build", 11), ("KirOS", 12), ("OpenCode", 10)],
    1,
):
    add(
        "editor.cli." + name.lower().split()[0],
        f"Teamdialog · CLI · {i}",
        name,
        "changeCLI → Modellliste für " + name,
        f"w:{line}",
        "keine aktive Sitzung",
    )
for i, (key, name, action) in enumerate(
    [
        ("overview", "Übersicht", "CLI, Startmodell und ggf. Rolle"),
        ("configuration", "Konfiguration", "Profilangaben oder Teameditor"),
        ("sessions", "Sitzungen", "Sitzungen und Start"),
        ("communication", "Kommunikation", "Teamverknüpfung, Nachrichtenstatus nicht verfügbar"),
        ("permissions", "Berechtigungen", "Freigabestatus nicht verfügbar"),
    ],
    1,
):
    add(
        "profile.tab." + key,
        f"Profil · unter Titel · Segment {i}",
        name,
        action,
        f"w:{1232 + i}",
        "Profil gewählt",
    )
for key, pos, name, action, line, state in [
    ("profile.back", "Profil · Navigation", "Zurück zu den Terminals", "onBack", 1317, "Profil"),
    ("profile.edit", "Profil · Konfiguration", "Team bearbeiten", "editTeamMember", 935, "Team"),
    (
        "profile.wake",
        "Profil · Inhalt",
        "Kira bei Abschluss wecken",
        "toggleKiraWake",
        963,
        "Profil",
    ),
    (
        "profile.session",
        "Profil · Sitzungen",
        "{Sitzung}",
        "Terminal auswählen",
        1005,
        "je Sitzung",
    ),
    (
        "profile.start",
        "Profil · Sitzungen oder Solo-Übersicht",
        "Neue Sitzung / Starten",
        "addPane",
        1016,
        "Profil",
    ),
    ("launch.new", "Startleiste", "Neue Sitzung", "Mitgliedermenü", 1124, "Mitglieder vorhanden"),
    (
        "launch.member",
        "Neue Sitzung · bevorzugtes Profil zuerst",
        "{Mitglied}",
        "startMember",
        1133,
        "je Mitglied",
    ),
    (
        "launch.original",
        "Startleiste",
        "Codex-Original / Original schließen",
        "toggleOriginal",
        1055,
        "Original verfügbar",
    ),
    (
        "original.show",
        "Originalansicht",
        "Original anzeigen",
        "Schreibgeschützte Ansicht laden",
        1425,
        "Auswahl",
    ),
    ("session.tab", "CLI-Leiste links", "{Sitzung}", "Sitzung auswählen", 1821, "je Tab"),
    (
        "session.layout",
        "CLI-Leiste rechts · 1",
        "Terminalanordnung",
        "chooseLayout",
        1066,
        "Team gewählt",
    ),
    (
        "session.max",
        "CLI-Leiste rechts · nach Layout",
        "Terminal maximieren / Maximieren beenden",
        "toggleMaximize",
        1076,
        "Panel gewählt",
    ),
    (
        "session.copy",
        "CLI-Leiste rechts · nach Maximieren",
        "Sitzungskennung kopieren",
        "Zwischenablage ersetzen",
        1083,
        "Bridge-ID vorhanden",
    ),
    (
        "session.restart",
        "CLI-Leiste rechts · vor Auskoppeln",
        "Sitzung neu starten",
        "startPane",
        1091,
        "beendet",
    ),
    (
        "session.detach",
        "CLI-Leiste rechts · vor Schließen",
        "Terminal einkoppeln / auskoppeln",
        "reattach / detachSelected",
        1096,
        "Sitzung vorhanden",
    ),
    (
        "session.close",
        "CLI-Leiste Ende",
        "CLI-Tab schließen",
        "Bei laufender Sitzung nachfragen, sonst entfernen",
        1102,
        "Sitzungsabschluss geklärt",
    ),
    (
        "session.end",
        "Warnung · 1",
        "Sitzung beenden",
        "Terminal und Prozess schließen",
        1201,
        "laufende Sitzung",
    ),
    ("session.cancel", "Warnung · 2", "Abbrechen", "Sitzung erhalten", 1202, "laufende Sitzung"),
    ("session.status", "unter CLI-Leiste", "Status", "Fehlerbericht", 284, "bei Meldung"),
    ("pane.select", "Terminalkopf", "{Titel, Status}", "selectPane", 1573, "je Panel"),
    ("pane.reattach", "Panel · Platzhalter", "Einkoppeln", "reattach", 1576, "ausgekoppelt"),
    ("pane.start", "Panel · Platzhalter", "Sitzung starten", "startPane", 1583, "gespeichert"),
    ("pane.drag", "Panel · Kopf", "Ziehen", "Verschieben", 1589, "frei, nicht maximiert"),
    ("pane.resize", "Panel · Griff", "Ziehen", "Größe ändern", 1590, "frei, nicht maximiert"),
    ("pane.divider", "Trennsteg", "Ziehen", "dragDivider", 1606, "mehrere Panels"),
]:
    add(key, "Mitte · " + pos, name, action, f"w:{line}", state)
for i, (key, title) in enumerate(
    [
        ("single", "Einzeln"),
        ("grid", "Raster"),
        ("horizontal", "Nebeneinander"),
        ("vertical", "Untereinander"),
        ("free", "Frei anordnen"),
    ],
    1,
):
    add(
        "session.layout." + key,
        f"Terminalanordnung · {i}",
        title,
        "Layout → " + key,
        f"w:{1348 + i}",
    )
add(
    "results.help",
    "Details · y16",
    "Hinweis",
    "Nächste Schritte anzeigen",
    "r:187",
    "kontextabhängig",
)
add(
    "results.file",
    "Details · unter Ergebnisse",
    "{Datei, Zeit}",
    "choose → Vorschau",
    "r:158",
    "je Datei, max. 12",
)
add(
    "results.preview",
    "Details · unter Dateiliste",
    "Vorschau",
    "Ausgewählte Datei anzeigen",
    "r:220",
    "sofern verfügbar",
)
add(
    "results.finder",
    "Details · unten",
    "Im Finder zeigen",
    "Datei markieren oder Ordner öffnen",
    "r:119",
    "Ordner vorhanden",
)
writer = csv.writer(
    sys.stdout, delimiter="\t", lineterminator="\n", quoting=csv.QUOTE_NONE, quotechar=None
)
writer.writerow(
    [
        "id",
        "container_position",
        "element",
        "funktion_ziel",
        "zustand",
        "mausergebnis",
        "version",
        "commit",
        "quelle",
        "swift",
    ]
)
writer.writerows(rows)
