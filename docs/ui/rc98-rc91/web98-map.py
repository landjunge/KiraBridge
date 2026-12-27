"""Run from a KiraBridge checkout with RC98 objects. Python 3.9+, stdout TSV.

Index declarations, not visibility. Native hosts can hide the browser chrome.
JS entries describe template families, not live agents, menu values or teams.
Keep the hand-reviewed JS table specific to this pin. Re-audit on revision change.
"""

import csv
import re
import subprocess
import sys
from functools import lru_cache
from html.parser import HTMLParser

REV = "7eda9f72b3b7303b14c0857ac14dd08f82bc1593"
ROOT = "src/kirabridge/console_assets/"


@lru_cache(None)
def source(file):
    return subprocess.check_output(["git", "show", f"{REV}:{ROOT}{file}"], encoding="utf-8")


out = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
out.writerow(
    [
        "UI-ID",
        "Container",
        "Typ",
        "Name",
        "Funktion/Ziel laut Quelle",
        "Zustand laut Quelle",
        "Quelle",
        "Mausnachweis",
    ]
)
seen = set()


def emit(key, container, kind, label, action, state, file, line):
    assert key not in seen and 0 < int(line) <= len(source(file).splitlines()), key
    seen.add(key)
    out.writerow(
        ["web." + key, container, kind, label, action, state, f"{ROOT}{file}:{line}", "offen"]
    )


class Document(HTMLParser):
    """Retain enclosing labels and DOM ancestry, even on compressed lines."""

    def __init__(self, file):
        super().__init__()
        self.file = file
        self.stack = []
        self.labels = {}
        self.controls = []
        self.feed(source(file))
        self.close()

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        item = (tag, attr, [])
        if tag == "label" and "for" in attr:
            self.labels[attr["for"]] = item[2]
        if tag in {"a", "button", "summary", "input", "select", "textarea", "option"}:
            self.controls.append((self.getpos()[0], item, self.stack.copy()))
        if tag not in "br meta link input img hr source wbr".split():
            self.stack.append(item)

    def handle_data(self, data):
        for tag, _, parts in self.stack:
            if tag in {"button", "summary", "option", "label", "a"}:
                parts.append(data)

    def handle_endtag(self, tag):
        for i in reversed(range(len(self.stack))):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def write(self):
        for line, (tag, a, content), parents in self.controls:
            ids = [
                "#" + p["id"] if "id" in p else "." + p["class"].split()[0]
                for _, p, _ in parents
                if p.get("id") or p.get("class")
            ]
            container = " / ".join(ids) or self.file
            uid = a.get("id")
            data = next((k + "=" + v for k, v in a.items() if k.startswith("data-") and v), None)
            marker = data or a.get("href") or a.get("value") or tag
            key = (
                self.file.split(".")[0]
                + "."
                + (uid or ".".join([v.lstrip(".#") for v in ids[-2:]] + [marker]))
            )
            text = self.labels.get(uid) or next(
                (p for t, _, p in reversed(parents) if t == "label"), content
            )
            label = (
                a.get("aria-label")
                or a.get("title")
                or " ".join(" ".join(text).split())
                or uid
                or marker
            )
            state = [k for k in ("disabled", "hidden", "checked", "readonly") if k in a]
            state.extend(
                k + "=" + a[k] for k in ("aria-selected", "aria-pressed", "aria-expanded") if k in a
            )
            if any("hidden" in p for _, p, _ in parents):
                state.append("Container anfangs verborgen")
            kind = a.get("role") or (a.get("type", "text") if tag == "input" else tag)
            action = a.get("href") or a.get("aria-controls") or data or label
            if tag == "option":
                action = "Auswahl " + a.get("value", "")
            if tag == "summary":
                action = "Bereich auf-/zuklappen"
            if kind == "radio":
                action = "Rechtestufe vormerken " + a["value"]
            if kind == "checkbox":
                action = "Umschalten " + label
            if kind == "select":
                action = "Auswahl → " + (a.get("aria-controls") or uid)
            if kind in {"search", "text", "textarea", "number"}:
                action = "Eingabe → " + (a.get("aria-controls") or uid)
            if a.get("data-view") or a.get("data-go"):
                action = "showView → " + (a.get("data-go") or a.get("data-view"))
            action = {
                "refresh": "refresh(true, true)" if self.file == "index.html" else "refresh(true)",
                "terminal-refresh": "loadTerminals + pollTerminalInput",
                "coordinator-refresh": "openPanel → refresh",
                "reset-family-layout": "Layout zurücksetzen",
                "keyboard-load": "keyboard.profiles.get",
                "keyboard-refresh": "keyboard.profiles.list + apps.list",
                "keyboard-apps-refresh": "apps.list",
                "keyboard-capabilities": "checkCapabilities",
                "keyboard-new": "Neuer Profilentwurf",
                "keyboard-save": "keyboard.profiles.put",
                "keyboard-delete": "keyboard.profiles.delete",
                "keyboard-preview": "keyboard.profiles.resolve",
                "keyboard-run": "run_profile",
                "keyboard-discover": "keyboard.shortcuts.discover",
                "keyboard-menu-next": "keyboard.shortcuts.discover → nächste Seite",
                "keyboard-status": "poll",
                "older": "load(true)",
                "pause": "Aktualisierung anhalten oder fortsetzen",
                "save-log": "Gefilterte Einträge als Text speichern",
                "header-restart": "act(bridge,restart)",
                "terminal-send": "sendTerminalInput(text)",
                "terminal-return": "sendTerminalInput(key)",
                "terminal-new-codex": "act(codex,start)",
                "terminal-select": "Sitzung wählen → readTerminal",
                "agent-properties-back": "clearDetails",
                "protocol-open": "/protocol",
                "permissions-save": "/api/control/permissions",
                "mobile-start": "Dienst starten",
                "mobile-restart": "Dienst neu starten",
                "doctor-check": "doctor(false)",
                "doctor-repair": "doctor(true)",
                "cards-file": "/api/app-cards/import",
                "keyboard-send": "sendDirect",
                "agents-reload": "loadAgentCards",
                "coordinator-team": "Team für Sitzungen wählen",
                "status-refresh": "refresh(true)",
                "voice-retry": "refreshConnections",
                "inbox-refresh": "loadInbox",
                "cards-more": "load(true)",
                "apple-reload": "Apple-Katalog laden",
                "cards-reload": "App-Karten laden",
            }.get(uid, action)
            emit(
                key,
                container,
                kind,
                label,
                action,
                ", ".join(state) or "HTML-Vorgabe",
                self.file,
                line,
            )


for page in ("center.html", "protocol.html", "index.html", "showbox-panel.html"):
    Document(page).write()


# Each line: source line, container, stable semantic key, type, caption, effect, optional condition.
def templates(file, rows):
    for row in rows.strip().splitlines():
        ident, kind, label, action, *state = row.split("|")
        line, parent, key = ident.split()
        emit(
            parent + "." + key,
            parent,
            kind,
            label,
            action,
            "JS · " + (state[0] if state else "dynamisch"),
            file,
            line,
        )


templates(
    "center.js",
    """
150 processes start|button|Start|act(item.id,start)
150 processes restart|button|Neustart|act(item.id,restart)
244 pending-summary permissions|button|Offene Vorgänge|showView → permissions
254 permission-exceptions revoke|button|Ausnahme widerrufen|/api/control/permissions
275 macos-keyboard-permissions check|a|In Systemeinstellungen prüfen|links[check.resource]
306 voice-cards conversation|a|Gespräch öffnen|ChatGPT oder Grok → item.url|HTTPS
319 voice-cards approve|button|Verbindung freigeben|Grok-Verbindung bestätigen|ausstehend
452 cli-cards wake|checkbox|Kira bei Abschluss wecken|/api/cli/wake|\
Profil eingerichtet und aktivierbar
485 cli-cards details|button|Agentenname|selectAgent
495 cli-cards body|card|Kartenfläche|selectAgent
500 cli-cards profile|select|Profil|selectedCLIProfiles → renderAgentCards|mehrere Profile
517 cli-cards play|button|Starten|startAgent|sofern launchReason leer
518 cli-cards worker|button|W|selectAgent → Rechte & Fähigkeiten|Anzeige der Worker-Rolle
519 cli-cards coordinator|button|K|requestCoordinatorHandoff|role.type erforderlich
520 cli-cards housekeeper|button|H|Hausmeister · globale Betreiberrolle|immer deaktiviert
621 agent-panel-permissions capabilities|summary|Fähigkeiten|Liste auf-/zuklappen|nicht leer
621 agent-panel-permissions roots|summary|Ordner|Liste auf-/zuklappen|nicht leer
621 agent-panel-permissions read_roots|summary|Nur lesbare Ordner|Liste auf-/zuklappen|nicht leer
718 agent-panel-summary terminal|button|Terminal öffnen|showView → terminals
719 agent-panel-summary settings|button|Einstellungen|selectPropertyTab → configuration
720 agent-panel-summary rights|button|Rechte & Fähigkeiten|selectPropertyTab → permissions
759 agent-panel-sessions terminals|button|Terminals öffnen|showView → terminals
773 agent-panel-permissions rights|button|KiraBridge-Rechte öffnen|showView → permissions
815 agent-panel-communication refresh|button|Nachrichten aktualisieren|Agentennachrichten neu laden
1072 return-controls connect|button|Weckruf einrichten|changeChannel → connect
1075 return-controls chat|a|ChatGPT öffnen|Zielchat
1079 return-controls prompt|textarea|Nachricht für den Zielchat|Textvorlage|nur lesen
1089 return-controls copy|button|Chat-Nachricht kopieren|Zwischenablage
1105 return-controls target|select|Zielchat|target auswählen
1109 return-controls consent|checkbox|Prüfcode und Dauerabo|Zustimmung vormerken|Ziel ausgewählt
1113 return-controls probe|button|Empfangsprobe senden|changeChannel → probe|Ziel und Zustimmung
1121 return-controls code|input|Prüfcode|8 Ziffern eingeben
1123 return-controls confirm|button|Empfang bestätigen|changeChannel → confirm|8 Ziffern
1131 return-controls disconnect|button|Lokale Kopplung lösen|changeChannel → disconnect|pairing_id
1575 approvals approve|button|Jetzt senden / Erlauben|/api/tasks/{id}/approve
1575 approvals deny|button|Ablehnen|/api/tasks/{id}/deny
1684 worker-cards focus|button|Worker-Karte|focusWorker(agent_pid)
1902 apple-results item|summary|Apple-App|Details auf-/zuklappen
2074 cards-results field|select/input|Aktionsparameter|Wert nach spec.type wählen oder eingeben
2089 cards-results from|button|Werte über die passende Aktion ansehen|\
Suche → spec.values_from_action
2105 cards-results check|button|Prüfen|/api/app-cards/preflight
2107 cards-results run|button|Ausführen|/api/app-cards/run
2110 cards-results example|button|Beispiel einsetzen|Beispielwerte übernehmen
2161 cards-results technical|summary|Technische Angaben|Details auf-/zuklappen
2176 cards-results pick|button|App mit Aktionszahl|App filtern
2184 cards-results item|summary|Aktion|/api/app-cards/describe
2236 cards-websites site|summary|Website|Funktionen auf-/zuklappen
""",
)
for line, key, label, panel in [
    (562, "model", "Startmodell", "configuration"),
    (566, "effort", "Denkstufe", "configuration"),
    (570, "permission", "Rechte", "permissions"),
]:
    for parent in ("cli-cards", "agent-panel-" + panel):
        templates(
            "center.js",
            f"{line} {parent} {key}|select|{label}|launchChoices → nächster Start|mehrere Optionen",
        )
templates(
    "coordinator.js",
    "119 coordinator-candidates handoff|button|Koordinator wählen|"
    "requestHandoff(eligible)|berechtigte Sitzung",
)
templates(
    "protocol.js", "47 log-state retry|button|Erneut versuchen|Protokoll laden|Netzwerkfehler"
)
templates(
    "app.js",
    """
92 index details|summary|Details|Auftragsdetails auf-/zuklappen
114 pending approve|button|Erlauben|approve|created
114 pending deny|button|Ablehnen|deny|created
114 pending cancel|button|Abbrechen|deny|queued
132 recent evidence|summary|Nachweise|Belege auf-/zuklappen
""",
)
for app in re.findall(r'"id": "([^"]+)"', source("networkpunkt-appbar-catalog.js")):
    templates("networkpunkt-appbar.js", f"56 appbar {app}|button|{app}|open(item)")
    templates(
        "product-header.js", f"109 kb-tool-switcher {app}|button|{app}|App-Icon oder Dock-Übersicht"
    )
templates(
    "product-header.js",
    """
118 appbar kiros|button|KirOS|openKirOS
137 dialog close|button|Schließen|dialog.close
179 kb-tool-switcher kiros|button|KirOS|openKirOS
""",
)
for parent in ("agent-sidebar", "details-panel"):
    templates(
        "center-showboxes.mjs",
        f"""
42 {parent} regular-tab|tab|Standard|{parent}-regular
43 {parent} showbox-tab|tab|Showbox|{parent}-showbox
50 settings {parent}-enabled|checkbox|Showbox {parent}|Showbox aktivieren/deaktivieren
""",
    )
    templates(
        "showbox-panel.mjs",
        f"""
27 {parent} manage|summary|Kampagne verwalten|Verwaltung auf-/zuklappen
30 {parent} picker|select|Kampagne|Kampagne auswählen
33 {parent} file|file|Datei|Kampagne importieren
""",
    )
    templates(
        "showbox.mjs",
        f"""
785 {parent} next|button|Nächste Kampagne|move(1)
786 {parent} previous|button|Vorherige Kampagne|move(-1)
787 {parent} play|button|Abspielen / Stoppen|Wiedergabe umschalten|aktive Kampagne
792 {parent} sound|button|Ton|Ton umschalten|Video vorhanden
""",
    )
for index in range(13, 21):
    templates("keyboard.js", f"218 keyboard-key f{index}|option|F{index}|Taste wählen")
for key, label in re.findall(r'(\w+):"([^"]+)"', source("keyboard.js").splitlines()[218]):
    templates("keyboard.js", f"219 keyboard-key {key}|option|{label}|Taste wählen")
for index in range(10):
    templates(
        "keyboard.js", f"220 keyboard-key keypad_{index}|option|Ziffernblock {index}|Taste wählen"
    )

templates(
    "center.js",
    """
1935 apple-filter all|option|Alle|Nachweise ungefiltert
1926 apple-filter live|option|Live geprüft|Nachweis filtern
1926 apple-filter adapter|option|Adaptertest|Nachweis filtern
1927 apple-filter resources|option|Ressourcen|Nachweis filtern
1927 apple-filter blocked|option|Blockiert|Nachweis filtern
2205 cards-app all|option|Alle Apps|Apps ungefiltert
2206 cards-app known|option|App-Name|app.card_id filtern
2208 cards-effect all|option|Alles|Wirkung ungefiltert
2208 cards-effect read|option|Nur lesen|Wirkung filtern
2209 cards-effect write|option|Ändern|Wirkung filtern
2209 cards-effect destructive|option|Löschen|Wirkung filtern
""",
)
for key, label in re.findall(r'(\w+):"([^"]+)"', source("keyboard.js").splitlines()[10]):
    templates(
        "keyboard.js",
        f"57 keyboard-system-action {key}|option|{label}|Mac-Funktion wählen|laut Systemkatalog",
    )
