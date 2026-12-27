#!/usr/bin/env python3
"""Im KiraBridge-Repository starten und stdout als UTF-8-TSV ablegen.

Kuratierte native AppKit-Bedienorte aus den Swift-Dateien des Desktop-Builds.
Ein Eintrag pro statischer Variante. [...] steht für eine dynamische Instanz.
Enthält bedingte Pfade, keine Aussage über Erreichbarkeit im installierten Build.
Für einen neuen Pin die semantischen IDs erhalten, Zeilen und Menüvarianten mit
dem Diff abgleichen. Web-Inhalte und Systemmenüs separat aufnehmen.
"""

import csv
import subprocess
import sys
from functools import lru_cache

PIN = "7eda9f72b3b7303b14c0857ac14dd08f82bc1593"


@lru_cache(None)
def source(file):
    return subprocess.check_output(["git", "show", PIN + ":" + file], encoding="utf-8").splitlines()


writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
writer.writerow(
    ["id", "container", "element_de", "aktion_oder_ziel", "kontext", "quelle", "code", "maus"]
)
seen = set()


def group(file, prefix, container, entries):
    path = "integrations/desktop/" + file + ".swift"
    for entry in entries.strip().splitlines():
        line, key, label, action, state = entry.split("|")
        uid = prefix + "." + key
        code = source(path)[int(line) - 1].strip()
        if uid in seen or not code or code.startswith("//"):
            raise ValueError(entry)
        seen.add(uid)
        writer.writerow([uid, container, label, action, state, path + ":" + line, code, "offen"])


group(
    "main",
    "app",
    "macOS › App-Menü",
    """
307|about|Über [Produkt]|showAbout|App aktiv
312|quit|[Produkt] beenden|NSApplication.terminate|laufende Sitzungen beachten
""",
)
group(
    "main",
    "window",
    "Fenster › Titelzeile",
    """
441|close|Schließen|NSWindow.close|Systemknopf
441|minimize|Minimieren|NSWindow.miniaturize|Systemknopf
441|zoom|Zoom / Vollbild|Systemverhalten|Systemknopf
668|sidebar|Agenten / Teamleiste|toggleSidebar|links, breitenabhängig
670|magnet|Magnetmodus|toggleMagnet|mit Versionsangabe gruppiert
691|permissions|Rechte|openConsolePermissions|rechts, nur KiraBridge
693|settings|Einstellungen|openConsoleSettings|rechts, Popover
701|inspector|Details / Vorschau|toggleInspector|rechts, breitenabhängig
""",
)
for kind, line, container in [("icon", 72, "Symbole"), ("name", 92, "Namen")]:
    for pos, (key, title) in enumerate(
        zip(
            ["kirabridge", "threaddesk", "4allpass", "tollgate", "authority", "kiros"],
            ["KiraBridge", "ThreadDesk", "4AllPass", "TollGate", "Agent Authority", "KirOS"],
            strict=True,
        ),
        1,
    ):
        group(
            "FamilyShell",
            "header." + kind,
            f"Family-Header › {container} › {pos}",
            f"{line}|{key}|{title}|openProduct → {title}|abhängig von Host und Installation",
        )
group(
    "FamilyShell",
    "service",
    "Family-Header › neben Statuspunkt",
    """
287|restart|KiraBridge-Dienst neu starten|restartService → Rückfrage|nur KiraBridge
""",
)
group(
    "FamilyShell",
    "restart",
    "Dialog › Dienstneustart",
    """
358|cancel|Abbrechen|Dialog schließen|Standard
359|confirm|Neustart|Dienst neu starten|unterbricht ggf. Aufträge
""",
)
group(
    "FamilyShell",
    "settings",
    "Zahnrad › Einstellungen",
    """
379|language|Sprache|selectLanguage|Auswahl
458|de|Deutsch|Sprache de|Sprache
458|en|English|Sprache en|Sprache
380|appearance|Erscheinungsbild|selectTheme|Auswahl
461|light|Hell|Theme light|Erscheinungsbild
461|dark|Dunkel|Theme dark|Erscheinungsbild
412|folder|KiraBridge-Datenordner öffnen|openDataFolder|Ordnerauflösung
415|reset|Seitenleisten zurücksetzen|resetSidebarLayout|wenn verfügbar
393|left|Showbox links|showboxToggled → links|wenn verfügbar
394|right|Showbox rechts|showboxToggled → rechts|wenn verfügbar
""",
)
for side in ("links", "rechts"):
    group(
        "FamilyShowbox",
        "side." + side,
        "Seitenleiste " + side + " › direkt unter Header",
        f"""
128|regular|[Standardansicht]|tabChanged → Fachinhalt|Segment 1
129|showbox|Showbox {side}|tabChanged → /showbox-panel|Segment 2, aktivierte Showbox
""",
    )
group(
    "FamilyCenter",
    "center",
    "Mitte › obere Leiste",
    """
347|workspace|Arbeitsfläche|tabChanged → workspace|Segment 1
348|status|Status|tabChanged → status|Segment 2
351|inbox|Postfach|tabChanged → inbox|Segment 3
186|refresh|Aktualisieren|refreshPressed|Status / Postfach, vor Werkzeuge
144|tools|Werkzeuge|toolChanged|rechts
""",
)
for i, (key, label) in enumerate(
    zip(
        [
            "overview",
            "appCards",
            "appleApps",
            "terminals",
            "team",
            "keyboard",
            "doctor",
            "protocol",
        ],
        [
            "Arbeitsfläche",
            "App-Karten",
            "Apple-Apps",
            "Terminals",
            "Agentensitzungen",
            "Tastatur",
            "Diagnose",
            "Protokoll",
        ],
        strict=True,
    ),
    1,
):
    file, line = ("FamilyCenter", 354) if key == "protocol" else ("FamilyData", 43)
    group(
        file, "tools", "Mitte › Werkzeuge", f"{line}|{key}|{label}|toolChanged → {key}|Eintrag {i}"
    )
group(
    "FamilyCenter",
    "status",
    "Mitte › Status",
    """
187|doctor|Diagnose|doctorPressed|oberhalb der Karten
188|protocol|Protokoll|protocolPressed|neben Diagnose
436|team|Team öffnen|openCard → team|Karte Koordinator
437|sessions|Sitzungen öffnen|openCard → team|Karte Agentensitzungen
438|approvals|Freigaben öffnen|openCard → permissions|Karte wartende Freigaben
""",
)
group(
    "FamilyCenter",
    "console",
    "Mitte › Arbeitsfläche",
    """
203|retry|Konsole neu laden|retryConsole|Ladefehler
252|web|Konsole|WKWebView|Web-Inhalte separat
""",
)
group(
    "FamilyCenter",
    "inbox",
    "Mitte › Postfach › Auswahl",
    """
145|picker|Team-Postfach auswählen|pickInbox|bei fehlender Verknüpfung, oberhalb Liste
514|item|[Postfach-ID]|pickInbox → Postfach anzeigen|pro Eintrag
""",
)
group(
    "FamilyInspector",
    "details",
    "Rechts › Agentendetails",
    """
30|terminals|Terminals öffnen|terminalsPressed|Agentenansicht
32|settings|Einstellungen und Rechte|settingsPressed|Agentenansicht
""",
)
group(
    "KirOSResultsView",
    "preview",
    "Rechts › Ergebnisse",
    """
119|finder|Finder|showInFinder|Vorschau
158|file|[Datei und Zeit]|choose → Vorschau|pro Ergebnis
""",
)
group(
    "FamilySidebar",
    "sidebar",
    "Links › Agenten / Team",
    """
493|agent|[Agent]|rowClicked → Auswahl|pro Agent
219|team|Team|teamChosen|Auswahl
286|none|Einzelmodus / Alle Agenten|onTeam(nil)|erster Eintrag
290|choice|[Teamname]|onTeam(id)|pro Team
297|new|Neues Team|onCreate|nach Trennlinie
227|create|Worker hinzufügen|onAddWorker|Einzelmodus
224|edit|Team bearbeiten / Teammitglieder bearbeiten|onEdit|unter Teamauswahl
329|member|[Mitglied]|memberClicked|pro Mitglied
144|worker|W · Worker|editTeam|Teamkarte
146|coord|K · Koordinator|editTeam|Teamkarte
149|caretaker|H · Hausmeister|kein onEdit|deaktiviert, globale Rolle außerhalb von Teams
""",
)
group(
    "KirOSWorkspace",
    "team",
    "KirOS › Mitte › Teammenü",
    """
1149|picker|[Teamkontext]|showTeamMenu|wenn showsTeamMenuInCenter
1160|none|Einzelmodus|chooseTeam|erster Eintrag
1165|choice|[Teamname]|chooseTeam|pro Team
1177|new|Neues Team|createTeam|nach Trennlinie
1179|add|Worker hinzufügen|addSoloWorker|Einzelmodus
1181|edit|Team bearbeiten|editSelectedTeam|Teammodus
""",
)
group(
    "KirOSWorkspace",
    "editor",
    "KirOS › Teamdialog",
    """
2089|name|Teamname|draft.name|Formular
2101|links|Optionale Verknüpfungen anzeigen|toggleLinks|Formular
2091|thread|ThreadDesk-Verknüpfung|draft.threadID|optional
2092|bridge|KiraBridge-Verknüpfung|draft.bridgeTeamID|optional
2115|add|Worker hinzufügen|addMember|neben Teammitglieder
2122|cancel|Abbrechen|cancelSheet|Fußzeile
2124|confirm|Auswahl bestätigen|saveSheet|Einzelworker
2125|save|Speichern|saveSheet|Team
""",
)
group(
    "KirOSWorkspace",
    "member",
    "KirOS › Teamdialog › Mitgliedszeile",
    """
2276|name|Name des Teammitglieds|nameField|pro Mitglied
2278|cli|CLI|changeCLI|pro Mitglied
2279|model|Modell|NSComboBox → selectedModelID|CLI-abhängig
2428|option|[Modell]|Modell auswählen|pro Katalogeintrag
2281|role|Teamrolle|roleChanged|Teambearbeitung
2331|worker|Worker|roleChanged → worker|Rollenmenü
2331|coord|Koordinator|roleChanged → coordinator|Rollenmenü
2282|wake|Kira bei Abschluss wecken|wake|Checkbox
2336|remove|Mitglied entfernen|onRemove|Minus, nur Team
""",
)
for i, (line, key, label) in enumerate(
    [
        (7, "codex", "Codex"),
        (8, "claude", "Claude"),
        (9, "qwen", "Qwen"),
        (11, "grok", "Grok Build"),
        (12, "kiros", "KirOS"),
        (10, "opencode", "OpenCode"),
    ],
    1,
):
    group(
        "KirOSWorkspace",
        "cli",
        "KirOS › Mitgliedszeile › CLI",
        f"{line}|{key}|{label}|changeCLI → {key}|Eintrag {i}",
    )
group(
    "KirOSWorkspace",
    "profile",
    "KirOS › Profileigenschaften",
    """
1256|back|Zurück|onBack|links
1234|overview|Übersicht|tabChosen → overview|Segment 1
1235|configuration|Konfiguration|tabChosen → configuration|Segment 2
1236|sessions|Sitzungen|tabChosen → sessions|Segment 3
1237|communication|Kommunikation|tabChosen → communication|Segment 4
1238|permissions|Berechtigungen|tabChosen → permissions|Segment 5
936|edit|Team bearbeiten|editTeamMember|Konfiguration, Teammodus
955|rights|KiraBridge-Rechte öffnen|Toolbar permissions|wenn verfügbar
1006|session|[Sitzung]|selectPane|pro Sitzung
1015|start|Starten|addPane|Einzelmodus
1016|new|Neue Sitzung|addPane|Teammodus
964|wake|Kira bei Abschluss wecken|toggleKiraWake → Speicherung|ausgewähltes Mitglied
""",
)
group(
    "KirOSWorkspace",
    "launch",
    "KirOS › Startleiste",
    """
1125|new|Neue Sitzung|newSessionMenu|Mitglieder vorhanden
1134|member|[Mitglied und Profil]|startMember|pro Mitglied
1056|original|Codex-Original|toggleOriginal|Original verfügbar
1057|close|Original schließen|toggleOriginal|Original offen
1064|check|Launcher prüfen|checkInstalledLauncher|wenn verfügbar
""",
)
group(
    "KirOSWorkspace",
    "session",
    "KirOS › CLI-Leiste",
    """
1822|tab|[Tabtitel]|select(id)|pro Tab
1067|layout|Terminalanordnung|chooseLayout|Auswahl
1350|single|Einzeln|setLayout → single|Terminalanordnung
1351|grid|Raster|setLayout → grid|Terminalanordnung
1352|horizontal|Nebeneinander|setLayout → horizontal|Terminalanordnung
1353|vertical|Untereinander|setLayout → vertical|Terminalanordnung
1354|free|Frei anordnen|setLayout → free|Terminalanordnung
1078|max|Terminal maximieren|toggleMaximize|Auswahl
1077|restore|Maximieren beenden|toggleMaximize|maximiert
1084|copy|Sitzungskennung kopieren|Zwischenablage ersetzen|Kennung vorhanden
1092|restart|Sitzung neu starten|startPane|beendet
1097|attach|Terminal einkoppeln|reattach|ausgekoppelt
1098|detach|Terminal auskoppeln|detachSelected|eingekoppelt
1103|close|CLI-Tab schließen|requestRemovePane|bedingt aktiv
""",
)
group(
    "KirOSWorkspace",
    "pane",
    "KirOS › Terminalfläche",
    """
1426|original|Original anzeigen|choose|Codex
1574|select|Titelleiste|selectPane|pro Terminal
1577|attach|Einkoppeln|reattach|ausgekoppelt
1581|terminal|Terminal|Eingabe an Sitzung|aktive Sitzung
1584|start|Sitzung starten|startPane|gespeicherte CLI-Sitzung
1590|move|Titelleiste ziehen|dragPane|frei
1591|resize|Griff ziehen|dragPane resize|frei
1607|divider|Trennlinie ziehen|dragDivider|geteilte Flächen
""",
)
group(
    "KirOSWorkspace",
    "end",
    "KirOS › Rückfrage zum Sitzungsende",
    """
1202|confirm|Sitzung beenden|Sitzung beenden|Rückfrage
1203|cancel|Abbrechen|Dialog schließen|Rückfrage
""",
)
group(
    "main",
    "dialog",
    "Dialoge",
    """
1017|retry|Erneut versuchen|bootstrap|Startfehler mit Wiederholung
1018|close|Schließen|Dialog schließen|Startfehler
1144|ok|OK|completionHandler(true)|Web-Rückfrage
1145|cancel|Abbrechen|completionHandler(false)|Web-Rückfrage
""",
)
group(
    "FamilyCollectionBar",
    "collection",
    "Family › Sammlungsleiste",
    """
35|menu|Tabs wählen|Auswahl öffnen|bedingt
68|original|Original|openOriginal|rechts
""",
)
for k in ["K1", "K2", "K3"]:
    group(
        "FamilyCollectionBar",
        "collection",
        "Family › Sammlungsleiste",
        f"""
63|select.{k}|{k}|selectSegment → {k}|eingeblendete Tabs
112|toggle.{k}|{k}|toggle → {k}|Tabs wählen
""",
    )
group(
    "ThreadDeskFamilyView",
    "embedded",
    "Family › eingebettete ThreadDesk-Ansicht",
    """
148|search|Markierte Threads suchen|Suche|bedingt
149|threads|[Thread]|Tabellenauswahl|je Thread
150|outline|[Gliederung]|Baumauswahl|je Knoten
160|more|Weitere laden / Neu laden|loadMoreCollection|Sammlung
161|page|Weitere / Erneut versuchen|loadMoreDocument|Dokument
162|open|Auswahl anzeigen / [Seitenziel]|openSelectedLink|Auswahl
163|back|Zurück|goBack|bedingt
164|refresh|Aktualisieren|reloadCollection|Sammlung
""",
)
