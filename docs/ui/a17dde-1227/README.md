# KiraBridge und KirOS · sichtbare Teilprüfung vom 27.12.2026

Quellstand `6749c5f72ce0f7f0dc71fee59b3b049dd347f63a` auf der [RC98/RC91-Karte](../rc98-rc91/README.md) mit [Mausprotokoll](../rc98-rc91/maus.md). Die damaligen Messwerte und Aufnahmen bleiben unverändert. Die Änderungen betreffen den gemeinsamen Desktop-Quellcode in KiraBridge. Kein Release und keine Installation dieses Stands.

## Änderungen gegenüber den bisherigen IDs

| Bisher | Neues Verhalten |
| --- | --- |
| window.sidebar, window.magnet | Beide Leistenknöpfe rechts, Magnet einzeln zentriert, Version links. Tooltip benennt Zustand und Aktion. Leisten weiter 292 pt. |
| Family-Icon und Text | Reguläre Fensterprozesse zählen als Ziel. Fehler mit Ziel, Uhrzeit und Grund. Beim erfolgreichen Wechsel verschwindet die betreffende Meldung. |
| status.team, status.sessions | Agentensitzungen führt zur Koordination, Terminals öffnen zur Terminalauswahl. Der Zähler unterscheidet Laden und fehlende Daten. |
| kiros.picker.open, .new, .worker | Auswahl in der Mitte auch bei geöffneten Seitenleisten. Direkter Einstieg im leeren Bereich. Gespeicherte Einzelworker über Untermenü auswählbar. |
| kiros.left.role.worker, .coordinator, .caretaker | Gespeicherte Rolle und **Rolle ändern** ersetzen W/K. **Profil bearbeiten** für Einzelworker. H entfällt im Team. |
| kiros.editor.model, .item, .save | Eigene Spalte, **Kosten anzeigen**, Verfügbarkeit direkt am Feld. Fehler verschwindet nach gültiger Auswahl. |
| web.cli-cards.worker, .coordinator, .housekeeper | Eigenschaften und Koordinationsaktion getrennt ausgeschrieben. Globale Rolle separat erklärt. |
| web.cli-cards.play, .model, .effort, .permission | Werte für den nächsten Start gruppiert. Bei beobachteter aktiver CLI führt **Terminal wählen** zur Auswahl. |

## Prüfergebnisse

- macOS Intel. Die korrigierte Swift-Funktion in einem separaten Prüfprogramm aktivierte die bereits laufenden Fenster KirOS RC91 → KiraBridge RC98 → KirOS RC91. Vorderste Anwendung und vorderstes sichtbares Fenster stimmten überein. Alle drei Messungen ergaben (560, 299), 1440 × 818 pt. KiraBridge hatte zusätzlich einen Hilfsprozess mit derselben Bundle-ID. Die Ausgangsrahmen waren bereits gleich. Übernahme abweichender Rahmen separat im isolierten AppKit-Magnettest geprüft.
- [Einstieg](visible-entry.png) → Neues Team → zwei Mitglieder → [Qwen ohne Katalog](visible-qwen.png) → zwei bestätigte [Testmodelle mit Preisdetails](visible-prices.png) → Abbrechen. Sichtbares AppKit-Testfenster mit synthetischen Katalogantworten, programmatisch betätigten Steuerelementen und macOS-Fensteraufnahmen. Editor 650 × 410 pt, beide CLI-Spalten bei x = 163 pt. Kein roter Hinweis nach gültiger Auswahl. Unabhängige Sichtprüfung der Bilder bestätigt die Beschriftung.
- [Einzelworker](solo-result.png) im nativen Workspace-Test mit eigenen PTYs und Testdaten. Ohne ausgewähltes Team erstellt, über die Profilaktion geändert, erneut ausgewählt und gestartet. Die lokale Shell berechnete aus `sum 17 25` die sichtbare Antwort `owned-sum: 42`. Rücklesung über den gebundenen Terminalkanal bestätigt. Alle drei Testprozesse beendet. Der Name codex#3 bezeichnet eine Testverbindung. Keine externe Modellantwort.
- [CLI-Karten](cli.png) in Chrome mit simulierten Zuständen in drei Fenstergrößen geprüft. Die Versionszeile im Bild stammt aus Testdaten. Der Browser meldete beim Schließen „Target closed“, die Prüfung endete erfolgreich.
- Desktop-Swift-Typprüfung ohne Fehler. Gezielte Tests für Navigation, Toolbar, Magnet, Workspace, Rollen und Hausmeisterauftrag bestanden. Der erste Workspace-Lauf las die PTY-Breite zu früh. Ein zweiter Lauf zeigte eine umgebrochene Modellzeile bei verkleinerter Terminalfläche. Die Prüfung wartet auf die Renderergröße und hält bei zwei 292-pt-Leisten die ursprüngliche 900-pt-Arbeitsfläche ein. Die schmale Ansicht bleibt Teil der Layoutprüfung. Für die Modellnavigation im schmalen Terminal liegt keine erfolgreiche Abnahme vor.
- Hausmeister separat geprüft. Der synthetische Auftrag akzeptiert die gebundene Sitzung ohne Team und weist eine fremde Sitzung zurück. In der lokalen Konfigurationsdatei war keine globale Hausmeisterbindung eingetragen. Live-Betrieb mit KirOS, 4AllPass und TollGate sowie echte CLI-Modellantworten bleiben offen.
- Ein separater Git-Mergetest mit Discord `444aea95` und Showbox `78ee3b1d` ergab jeweils keine Textkonflikte. Keine Zusammenführung oder Änderung dieser Zweige.

## Noch am installierten Paar zu prüfen

Nach gemeinsamer Auslieferung die beiden aktualisierten Versionsstände prüfen, die Fenster unterschiedlich anordnen, Magnet umschalten und per Icon und Text in beide Richtungen wechseln. Außenrahmen, Fehlermeldung, Magnetmitte und beide Leistenknöpfe messen. Den Editor mit echten Katalogantworten und beiden Showboxen prüfen. Keine Bestätigung für die übrigen Family-Ziele, Showbox-Steuerung oder einen produktiven Dienststart aus diesem Lauf ableiten.
