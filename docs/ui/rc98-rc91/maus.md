# Mausprotokoll · 26.12.2026 · 23:19–23:32 MEZ

**Teilabnahme mit Fehlern.** Die sichtbare Prüfung begann nach Freigabe der App-Steuerung durch Claude. Die Mausereignisse wurden im Vordergrund in der macOS-Sitzung ausgelöst. Fensterbilder, Prozessfokus und bei Bedarf Bedienungshilfen lieferten die Rückmeldung. Für den Teamnamen wurde Text eingegeben. Die folgenden IDs ergänzen die statischen Tabellen. Ein geöffnetes Menü bestätigt nur den Zugriff auf die Auswahl.

## KirOS RC91 · Team und Worker

![Gespeichertes Testteam mit zwei Rollen](bilder/team.png)

| ID oder Gruppe | Ergebnis |
|---|---|
| kiros.picker.open, .new | Einzelmodus bei (348,156) → Neues Team → leeres Formular. Kein direkter Einstieg aus dem leeren Zentrum. |
| kiros.editor.name, .add | UI-Test 1226-2319 eingetragen. Worker hinzufügen bei (954,262) legt unten eine Zeile mit Codex und Worker an. |
| kiros.editor.cli.* | Per Maus alle sechs gewählt. Reihenfolge des Tests Qwen → Codex, zweite Zeile Claude → Grok Build → OpenCode → KirOS → Codex. Die CLI-Anzeige folgte jeweils. Nur für Codex ist die erfolgreiche Modellwahl belegt. |
| kiros.editor.role, .role.coordinator, .model, .save | Worker auf Koordinator gestellt. Qwen zeigte ein inaktives Modellfeld. Speichern zeigte die [TollGate-Anforderung](bilder/qwen.png). Keine erkennbare Abhilfe im Feld. |
| kiros.editor.model.item, .save | Erste Zeile Codex mit gpt-6.2-astra, zweite Codex mit gpt-6.2-sol als Worker. Speichern bei (1164,585) schloss den Dialog. Mit beiden Showboxen blieb der Teamname verborgen. Erst Agenten zeigte die Auswahl und beide Rollen. |
| kiros.left.profile, kiros.profile.tab.*, kiros.profile.back | Klick auf die zweite Karte → Übersicht mit gespeicherter Rolle Worker. Konfiguration zeigt Team bearbeiten. Sitzungen meldet keine eigene Sitzung. Kommunikation nennt die fehlende Teamverknüpfung. Berechtigungen meldet fehlenden Freigabestatus. Zurück zu den Terminals führt zum Leerzustand. |
| kiros.left.role.worker, .role.coordinator, .edit | W bei (35,408), K bei (64,319) und Team bearbeiten öffneten denselben Editor mit den gespeicherten Werten. Optionale Verknüpfungen einblenden zeigte zwei leere Felder. Abbrechen führte zurück. |
| kiros.launch.new, kiros.session.layout.* | Neue Sitzung listete beide Modelle mit korrekten Rollen. Einzeln, Raster, Untereinander, Nebeneinander, Frei anordnen und zurück zu Einzeln jeweils am ausgewählten Text bestätigt. Ohne Terminalflächen ist die Anordnung selbst ungeprüft. |
| kiros.left.solo, kiros.picker.worker, kiros.editor.confirm, .cancel | Einzelmodus wiedergewählt. Das Testteam blieb im Menü gelistet. Worker hinzufügen öffnete den Einzeldialog. Ohne Modell erschien beim Bestätigen der Hinweis. Abgebrochen. |

**Konkrete Korrektur für den Editor.** Nach der Modellauswahl sprang die Breite von ca. 650 auf 1.010 pt. Die langen Preisangaben verschoben den Button „Worker hinzufügen“ um etwa 180 pt und die CLI-Spalten der beiden Zeilen lagen bis zu 426 pt auseinander. Modellname in einer festen Spalte, Preise unter „Kosten anzeigen“, neue Zeilen oben beginnen lassen. Die rote Fehlermeldung blieb auch nach zwei gültigen Modellen bis zum erfolgreichen Speichern stehen. Bei gültiger Auswahl ausblenden und bei fehlender Modellliste den Grund direkt am Feld zeigen.

## KiraBridge RC98

| ID oder Gruppe | Ergebnis |
|---|---|
| center.workspace, .status, .inbox | Arbeitsfläche, Status und Postfach erreichbar. Nach Laden erschien die Nachrichtenliste. Die Terminalzahl wechselte von „Nicht verfügbar“ auf 3. „Wird geladen“ und „Nicht verfügbar“ unterscheiden. Die Arbeitsfläche meldete zeitweise eine unterbrochene ChatGPT-Verbindung trotz laufender Bridge. |
| center.tools, tools.overview, .appCards, .appleApps, .terminals | Menü geöffnet. Arbeitsfläche mit Sprachassistenten, App-Karten mit Suche und Import, Apple-Apps mit App-Liste, Terminals mit Sitzungsauswahl. Der Sitzungskatalog meldete unvollständige Erfassung. |
| tools.team, .keyboard, .doctor, .protocol | Agentensitzungen mit Team und Koordinator, Tastatur mit Anleitung, Diagnose mit Reparatur-Doktor, Protokoll in eigenem Fenster (1000 × 778). Das Protokoll wurde über seinen roten Fensterknopf geschlossen. |
| status.team, .sessions, .approvals, window.permissions | (371,327) und (663,327) führten beide zu Agentensitzungen. „Freigaben öffnen“ und der Monitor-Knopf öffneten Rechte. Zur Übersicht führte zurück. Keine Freigabe verändert. |
| web.cli-cards.worker, web.center.agent-tab-*, web.center.agent-properties-back | W auf Codex bei (762,493) nach Scrollen öffnete Eigenschaften → Berechtigungen. Übersicht, Konfiguration, Sitzungen, Kommunikation, Berechtigungen und zurück zur Übersicht bestätigt. Keine Koordinationsübergabe. |

## Beide Apps

- **App-Menü** · Über KiraBridge bzw. Über KirOS geöffnet, Versionen 0.8.0rc98 (7eda9f7) und 0.8.0rc91 (735825b) abgelesen und Dialoge geschlossen.
- **Fenster** · Linke und rechte Leiste einzeln aus- und wieder eingeblendet. Agenten, Details und beide Showbox-Tabs geöffnet. In beiden Einstellungen Deutsch → English → Deutsch und Dunkel → Hell → Dunkel durchgeführt und Endwerte gelesen.
- **Showboxen** · Links und rechts jeweils Stopp → Wiedergabe und Verwaltung auf → zu bestätigt. Nächste, vorherige und Ton meldeten in beiden Apps deaktiviert. „Choose File“ und „no file selected“ passen nicht zur deutschen Oberfläche. Keine Kampagne importiert.
- **Magnet und App-Wechsel** · KirOS-Schalter bei (650,19) setzte beide Werte auf Aktiv. KirOS → KiraBridge scheiterte per Icon (602,72) und Text (435,116). KiraBridge separat fokussiert. KiraBridge → KirOS per Text gelang mit unveränderten Außenmaßen (560,299,1440,818). Ausgangswert Aus in beiden Apps wiederhergestellt. Auch dann gelang KiraBridge → KirOS per Icon und scheiterte die Gegenrichtung per Text. Die alte Fehlermeldung blieb nach erfolgreichem Hinwechsel stehen. Ziel, Ursache und Zeitpunkt anzeigen, bei Erfolg veraltete Meldung entfernen. Gleiche Ausgangsmaße belegen keine Übernahme aus abweichender Lage.

![KirOS bleibt nach dem Klick auf KiraBridge im Vordergrund](bilder/failure.png)

## Grenzen und Endzustand

Keine vollständige Freigabe. Nicht durchlaufen sind unter anderem die übrigen Family-Ziele, Kaltstart, Zoom und Minimieren, Datenordner und Zurücksetzen, alle Filter, dynamischen Untermenüs, weiteren Karten und Einzelaktionen, aktive Terminals, Sitzungssteuerung, Rechteänderungen, Dienstneustart, Entkopplung, Beenden und die Wiederprüfung nach Korrektur. Keine neuen Modellaufträge oder CLI-Sitzungen. KirOS steht auf Einzelmodus. Das angelegte Testteam bleibt ohne Verknüpfungen gespeichert. Im Teammenü war keine Löschfunktion vorhanden. Keine direkte Änderung am Datenspeicher.
